import os
from flask import request, jsonify, Blueprint, current_app, send_from_directory
from sqlalchemy import asc, or_, and_, case
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import pytz
import jwt
import json
from flask_mail import Message
from .models import (Empleado, Proyecto, Historial, Cargo, Segmento, TokenRecuperacion,
                     VacanteProgramada, TURNO_DEFAULT, normalizar_turno)
from .usuarios import token_required, generate_numeric_token 
from empleados import db, mail
from decimal import Decimal
from .tiempo import ahora_mx, fin_del_dia, inicio_del_dia
from datetime import timedelta

bp =Blueprint('empleado', __name__, url_prefix = '/empleado')

PROFILE_UPLOAD_FOLDER = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'uploads', 'profile_pictures'))
INE_UPLOAD_FOLDER = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'uploads', 'ine'))
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg"}

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    

# La fecha de egreso por cambio será el día anterior a la fecha de ingreso al nuevo proyecto
def fecha_egreso_por_cambio(fecha_ingreso_nueva):
    return fin_del_dia(fecha_ingreso_nueva - timedelta(days=1))


def calcular_fecha_ingreso_nueva(proyecto, segmento_ids_empleado, segmentos_validos, ahora):
    """
    Fecha nominal de ingreso al proyecto nuevo:
      - con segmentos  -> fecha_inicio del primer segmento asignado
      - sin segmentos  -> fecha_inicio del proyecto
    Devuelve None si todos los segmentos enviados ya terminaron.
    """
    if not segmento_ids_empleado or 0 in segmento_ids_empleado:
        return proyecto.fecha_inicio

    segmentos = []
    for segmento_id in segmento_ids_empleado:
        if segmento_id not in segmentos_validos:
            raise ValueError(f'Segmento con id {segmento_id} no pertenece al proyecto {proyecto.id}')
        segmento = Segmento.query.get(segmento_id)
        if not segmento or segmento.fecha_fin < ahora:
            continue                                    # segmento ya terminó, se ignora
        segmentos.append(segmento)

    if not segmentos:
        return None
    return min(s.fecha_inicio for s in segmentos)        # el primer segmento


def _fin_mas_lejano(a, b):
    """None significa 'sin fecha de fin', así que gana sobre cualquier fecha."""
    if a is None or b is None:
        return None
    return max(a, b)


def quiere_cambio(valor):
    """El 1 con el que el front pide mover al empleado llega como número, como texto o
    como booleano según la pantalla; comparado directo contra 1, un '1' de texto se
    ignoraba en silencio y el movimiento se convertía en un alta."""
    if isinstance(valor, str):
        valor = valor.strip()
    try:
        return int(valor) == 1
    except (TypeError, ValueError):
        return False


def programar_salidas_por_cambio(empleado, proyecto_destino, fecha_corte, ahora,
                                 cargo_destino_id=None, turno_destino=None):
    """
    Cierra los historiales vigentes del empleado en otros proyectos y crea una
    VacanteProgramada por (proyecto, cargo, turno) por todo el tiempo que queda del proyecto actual.

    Cada plaza se libera por separado: si el empleado pasa al turno nocturno, la plaza
    que deja en matutino genera su propia vacante aunque sea el mismo proyecto.
    """
    nueva_egreso = fecha_egreso_por_cambio(fecha_corte)   # dia anterior a la fecha de ingreso al nuevo proyetco
    afectados = {}                                        # (proyecto_id, cargo_id, turno) -> acumulador

    historiales = (
        Historial.query
        .filter(Historial.empleado_id == empleado.id)
        .filter(or_(Historial.fecha_egreso.is_(None), Historial.fecha_egreso >= ahora))
        .order_by(Historial.fecha_ingreso.asc())
        .all()
    )

    for historial in historiales:
        # La plaza a la que va a entrar no se libera; el resto de sus asignaciones en
        # ese mismo proyecto (otro cargo u otro turno) sí, porque las va a dejar.
        if (historial.proyecto_id == proyecto_destino.id
                and (cargo_destino_id is None or historial.cargo_id == cargo_destino_id)
                and (turno_destino is None or historial.turno == turno_destino)):
            continue

        # --- CASO 1: termina ese segmento/proyecto antes de irse. No hay traslape,
        # su fecha_egreso se queda tal cual y no se genera vacante.
        if historial.fecha_egreso is not None and historial.fecha_egreso <= nueva_egreso:
            continue

        if historial.cargo_id == 1:
            # Del proyecto al que va sigue siendo encargado, si es que ahí va a tomar
            # otra plaza. De un proyecto ajeno no se le puede sacar en este endpoint:
            # proyecto.empleado_id es obligatorio y aquí no hay a quién dejar en su lugar.
            if historial.proyecto_id == proyecto_destino.id:
                continue
            raise ValueError(
                f'{empleado.nombre} es el encargado del proyecto {historial.nombre_proyecto}. '
                f'Cambia primero el encargado de ese proyecto y vuelve a intentarlo')

        # Se copia todo ANTES de tocar el historial: en el caso 3 la fila desaparece.
        proyecto_id = historial.proyecto_id
        cargo_id = historial.cargo_id
        turno = historial.turno
        segmento_id = historial.segmento_id
        fin_original = historial.fecha_egreso
        sueldo_ref = historial.sueldo
        tipo_sueldo_ref = historial.tipo_sueldo

        # --- CASO 3: ese segmento empezaba después de que se va. No va a estar,
                    # así que el registro se elimina del historial.
        if historial.fecha_ingreso is not None and historial.fecha_ingreso >= fecha_corte:
            fecha_hueco = historial.fecha_ingreso        # el hueco arranca al iniciar el segmento
            motivo = 'segmento_cancelado'
            origen_id = None                             # la fila deja de existir
            db.session.delete(historial)
        else:
            # --- CASO 2: se va a medio segmento o a medio proyecto.
            historial.fecha_egreso = nueva_egreso
            fecha_hueco = inicio_del_dia(nueva_egreso + timedelta(days=1))  # día siguiente
            motivo = 'recorte_por_cambio'
            origen_id = historial.id
          
        clave = (proyecto_id, cargo_id, turno)
        acc = afectados.get(clave)
        if acc is None: #Si no se habia agregado ese proyecto/cargo/turno al diccionario, se agrega con los valores iniciales
            afectados[clave] = {
                'fecha_disponible': fecha_hueco,
                'fecha_fin_cobertura': fin_original,
                'segmentos': [segmento_id] if segmento_id else [], #si hay segmento se agrega a la lista
                'sueldo': sueldo_ref,
                'tipo_sueldo': tipo_sueldo_ref,
                'motivo': motivo,
                'historial_origen_id': origen_id,
            }
        else:
            acc['fecha_disponible'] = min(acc['fecha_disponible'], fecha_hueco) #primera vez que queda disponible la vacante
            acc['fecha_fin_cobertura'] = _fin_mas_lejano(acc['fecha_fin_cobertura'], fin_original) #la fecha fin de la vacante es la mas lejana de todos los historiales
            if segmento_id and segmento_id not in acc['segmentos']:
                acc['segmentos'].append(segmento_id)
            if acc['historial_origen_id'] is None:
                acc['historial_origen_id'] = origen_id
            if acc['motivo'] == 'segmento_cancelado' and motivo == 'recorte_por_cambio':
                acc['motivo'] = motivo                   # el recorte es mas crítico que segmento_cancelado manda para el mensaje

    vacantes = []
    for (proyecto_id, cargo_id, turno), acc in afectados.items():
        # Una sola vacante pendiente por (proyecto, cargo, turno, empleado que se va)
        vacante = VacanteProgramada.query.filter_by(
            proyecto_id=proyecto_id, cargo_id=cargo_id, turno=turno,
            empleado_saliente_id=empleado.id, estado='pendiente',
        ).first()
        if vacante is None:
            vacante = VacanteProgramada(
                proyecto_id=proyecto_id,
                cargo_id=cargo_id,
                turno=turno,
                empleado_saliente_id=empleado.id,
                nombre_empleado_saliente=empleado.nombre,
                estado='pendiente',
            )
            db.session.add(vacante)

        vacante.fecha_disponible = acc['fecha_disponible']
        vacante.fecha_fin_cobertura = acc['fecha_fin_cobertura']
        vacante.segmentos_afectados = json.dumps(acc['segmentos']) if acc['segmentos'] else None
        vacante.segmento_id = acc['segmentos'][0] if acc['segmentos'] else None
        vacante.historial_origen_id = acc['historial_origen_id']
        vacante.proyecto_destino_id = proyecto_destino.id
        vacante.nombre_proyecto_destino = proyecto_destino.nombre
        vacante.sueldo_referencia = acc['sueldo']
        vacante.tipo_sueldo_referencia = acc['tipo_sueldo']
        vacante.motivo = acc['motivo']
        vacantes.append(vacante)

    return vacantes


def revertir_movimiento(empleado, proyecto_destino):
    """
    Deshace el movimiento que trajo a este empleado al proyecto destino:
    restaura su asignación anterior y elimina las vacantes que generó,
    junto con los reemplazos que ya se hubieran programado.
    """
    vacantes = VacanteProgramada.query.filter_by(
        empleado_saliente_id=empleado.id,
        proyecto_destino_id=proyecto_destino.id,
    ).filter(VacanteProgramada.estado != 'descartada').all()

    proyectos_tocados = set()

    for vacante in vacantes:
        proyectos_tocados.add(vacante.proyecto_id)

        # 1. Quitar al reemplazo que ya hubiera entrado a cubrir
        if vacante.estado == 'cubierta' and vacante.empleado_entrante_id:
            cobertura = (Historial.query
                         .filter(Historial.empleado_id == vacante.empleado_entrante_id,
                                 Historial.proyecto_id == vacante.proyecto_id,
                                 Historial.cargo_id == vacante.cargo_id,
                                 Historial.turno == vacante.turno,
                                 Historial.fecha_ingreso >= vacante.fecha_disponible)
                         .all())
            for historial in cobertura:
                db.session.delete(historial)

        # 2. Devolver al empleado a su proyecto anterior
        if vacante.historial_origen_id:
            # Caso 2: el historial existe, solo se le había recortado la fecha
            origen = Historial.query.get(vacante.historial_origen_id)
            if origen:
                origen.fecha_egreso = vacante.fecha_fin_cobertura
        else:
            # Caso 3: el historial se había eliminado, hay que recrearlo
            cargo = Cargo.query.get(vacante.cargo_id)
            create_historial(
                empleado.id, empleado.nombre, empleado.alias,
                vacante.proyecto_id, vacante.proyecto.nombre if vacante.proyecto else '',
                vacante.cargo_id, cargo.nombre if cargo else '',
                vacante.fecha_disponible, vacante.fecha_fin_cobertura,
                None, vacante.sueldo_referencia, vacante.segmento_id,
                vacante.tipo_sueldo_referencia, commit=False, turno=vacante.turno)

        # 3. Eliminar la vacante
        db.session.delete(vacante)

    return proyectos_tocados


def crear_historiales_en_proyecto(empleado, proyecto, cargo_id, sueldo, tipo_sueldo,
                                  segmento_ids_empleado, segmentos_validos, ahora,
                                  fecha_ingreso_forzada=None, turno=TURNO_DEFAULT):
    nombre_cargo = Cargo.query.get(cargo_id).nombre
    turno = normalizar_turno(turno)
    creados = []

    if not segmento_ids_empleado or 0 in segmento_ids_empleado:
        # Nadie entra con fecha retroactiva: si el proyecto ya arrancó, entra hoy. Antedatar
        # al inicio del proyecto lo pondría a traslapar con la plaza que viene dejando.
        ingreso = fecha_ingreso_forzada or max(inicio_del_dia(ahora), proyecto.fecha_inicio)
        validar_asignacion_disponible(empleado, proyecto, cargo_id, turno,
                                      ingreso, proyecto.fecha_fin)
        creados.append(create_historial(
            empleado.id, empleado.nombre, empleado.alias, proyecto.id, proyecto.nombre,
            cargo_id, nombre_cargo, ingreso,
            proyecto.fecha_fin, None, sueldo, None, tipo_sueldo, commit=False, turno=turno))
        return creados

    for segmento_id in segmento_ids_empleado:
        if segmento_id not in segmentos_validos:
            raise ValueError(f'Segmento con id {segmento_id} no pertenece al proyecto {proyecto.id}')
        segmento = Segmento.query.get(segmento_id)
        if not segmento or segmento.fecha_fin < ahora:
            continue
        ingreso = fecha_ingreso_forzada or max(inicio_del_dia(ahora), segmento.fecha_inicio)
        if ingreso > segmento.fecha_fin:
            continue
        validar_asignacion_disponible(empleado, proyecto, cargo_id, turno,
                                      ingreso, segmento.fecha_fin)
        creados.append(create_historial(
            empleado.id, empleado.nombre, empleado.alias, proyecto.id, proyecto.nombre,
            cargo_id, nombre_cargo, ingreso, segmento.fecha_fin, None, sueldo,
            segmento.id, tipo_sueldo, commit=False, turno=turno))

    return creados


def create_historial(empleado_id, nombre_empleado, alias, proyecto_id, nombre_proyecto, cargo_id, nombre_cargo, fecha_ingreso, fecha_egreso, calificacion, sueldo, segmento_id, tipo_sueldo, commit=True, turno=TURNO_DEFAULT):
    if fecha_egreso is not None:
        fecha_egreso = fin_del_dia(fecha_egreso)
    historial = Historial(empleado_id = empleado_id,
                          nombre_empleado = nombre_empleado,
                          alias = alias,
                          proyecto_id = proyecto_id,
                          nombre_proyecto = nombre_proyecto,
                          cargo_id = cargo_id,
                          nombre_cargo = nombre_cargo,
                          fecha_ingreso = fecha_ingreso,
                          fecha_egreso = fecha_egreso,
                          calificacion =calificacion,
                          sueldo=sueldo,
                          segmento_id=segmento_id,
                          tipo_sueldo=tipo_sueldo,
                          turno=normalizar_turno(turno)
                          )
    db.session.add(historial)
    if commit:
        db.session.commit()
    return historial


def traslapan(ingreso_a, egreso_a, ingreso_b, egreso_b):
    """None en un extremo significa 'abierto', así que traslapa con cualquier cosa."""
    if egreso_a is not None and ingreso_b is not None and egreso_a < ingreso_b:
        return False
    if egreso_b is not None and ingreso_a is not None and egreso_b < ingreso_a:
        return False
    return True


def validar_asignacion_disponible(empleado, proyecto, cargo_id, turno, ingreso, egreso):
    """
    Reglas de convivencia de una persona en la plantilla:
      - la misma plaza (proyecto + cargo + turno) no se puede ocupar dos veces a la vez;
      - un turno es exclusivo: nadie puede cubrirlo en dos proyectos al mismo tiempo.
    Cambiar de cargo dentro del mismo turno, o repetir cargo en otro turno, sí se permite.
    """
    vigentes = (Historial.query
                .filter(Historial.empleado_id == empleado.id,
                        Historial.turno == turno)
                .all())

    for historial in vigentes:
        if not traslapan(ingreso, egreso, historial.fecha_ingreso, historial.fecha_egreso):
            continue
        if historial.proyecto_id != proyecto.id:
            raise ValueError(
                f'{empleado.nombre} ya cubre el turno {turno} en el proyecto '
                f'{historial.nombre_proyecto} en esas fechas')
        if historial.cargo_id == cargo_id:
            raise ValueError(
                f'{empleado.nombre} ya está asignado como {historial.nombre_cargo} '
                f'en el turno {turno} de este proyecto en esas fechas')


@bp.route('/<int:empleado_id>/foto', methods=["POST"])
@token_required(user_type='empleado')
def upload_profile_foto(empleado_id):
    if "foto" not in request.files:
        return jsonify({"error": "No se envió ninguna imagen"}), 400
    
    file = request.files["foto"]
    if file.filename == "":
        return jsonify({"error": "Nombre de archivo inválido"}), 400

    empleado = Empleado.query.get(empleado_id)
    if not empleado: 
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    if file and allowed_file(file.filename):
        filename = secure_filename(f"empleado_{empleado_id}.{file.filename.rsplit('.', 1)[1].lower()}")
        filepath = os.path.join(PROFILE_UPLOAD_FOLDER, filename)
        file.save(filepath)

        empleado.foto_perfil = filepath
        db.session.commit()

        return jsonify({"message": "Imagen guardada con éxito", "filename": filename}), 200

    return jsonify({"error": "Formato de imagen no permitido"}), 400


@bp.route('/<int:empleado_id>/foto', methods=["GET"])
@token_required(user_type='empleado')
def get_profile_foto(empleado_id):
    empleado = Empleado.query.get(empleado_id)
    if not empleado: 
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400

    for ext in ALLOWED_EXTENSIONS:
        filename = f"empleado_{empleado_id}.{ext}"
        filepath = os.path.join(PROFILE_UPLOAD_FOLDER, filename)

        print(f"Buscando archivo: {filepath}")

        if os.path.exists(filepath):
            return send_from_directory(PROFILE_UPLOAD_FOLDER, filename)
    
    return jsonify({"error": "Imagen no encontrada"}), 404


@bp.route('/<int:empleado_id>/ineFrente', methods=["POST"])
@token_required(user_type='empleado')
def upload_ine_frente_foto(empleado_id):
    if "foto" not in request.files:
        return jsonify({"error": "No se envió ninguna imagen"}), 400
    
    file = request.files["foto"]
    if file.filename == "":
        return jsonify({"error": "Nombre de archivo inválido"}), 400

    empleado = Empleado.query.get(empleado_id)
    if not empleado: 
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    if file and allowed_file(file.filename):
        filename = secure_filename(f"empleado_{empleado_id}_frente.{file.filename.rsplit('.', 1)[1].lower()}")
        filepath = os.path.join(INE_UPLOAD_FOLDER, filename)
        file.save(filepath)

        empleado.ine_frente = filepath
        db.session.commit()

        return jsonify({"message": "Imagen guardada con éxito", "filename": filename}), 200

    return jsonify({"error": "Formato de imagen no permitido"}), 400


@bp.route('/<int:empleado_id>/ineFrente', methods=["GET"])
@token_required(user_type='empleado')
def get_ine_frente_foto(empleado_id):
    empleado = Empleado.query.get(empleado_id)
    if not empleado: 
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400

    for ext in ALLOWED_EXTENSIONS:
        filename = f"empleado_{empleado_id}_frente.{ext}"
        filepath = os.path.join(INE_UPLOAD_FOLDER, filename)

        print(f"Buscando archivo: {filepath}")

        if os.path.exists(filepath):
            return send_from_directory(INE_UPLOAD_FOLDER, filename)
    
    return jsonify({"error": "Imagen no encontrada"}), 404


@bp.route('/<int:empleado_id>/ineReverso', methods=["POST"])
@token_required(user_type='empleado')
def upload_ine_reverso_foto(empleado_id):
    if "foto" not in request.files:
        return jsonify({"error": "No se envió ninguna imagen"}), 400
    
    file = request.files["foto"]
    if file.filename == "":
        return jsonify({"error": "Nombre de archivo inválido"}), 400

    empleado = Empleado.query.get(empleado_id)
    if not empleado: 
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    if file and allowed_file(file.filename):
        filename = secure_filename(f"empleado_{empleado_id}_reverso.{file.filename.rsplit('.', 1)[1].lower()}")
        filepath = os.path.join(INE_UPLOAD_FOLDER, filename)
        file.save(filepath)

        empleado.ine_reverso = filepath
        db.session.commit()

        return jsonify({"message": "Imagen guardada con éxito", "filename": filename}), 200

    return jsonify({"error": "Formato de imagen no permitido"}), 400


@bp.route('/<int:empleado_id>/ineReverso', methods=["GET"])
@token_required(user_type='empleado')
def get_ine_reverso_foto(empleado_id):
    empleado = Empleado.query.get(empleado_id)
    if not empleado: 
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400

    for ext in ALLOWED_EXTENSIONS:
        filename = f"empleado_{empleado_id}_reverso.{ext}"
        filepath = os.path.join(INE_UPLOAD_FOLDER, filename)

        print(f"Buscando archivo: {filepath}")

        if os.path.exists(filepath):
            return send_from_directory(INE_UPLOAD_FOLDER, filename)
    
    return jsonify({"error": "Imagen no encontrada"}), 404


@bp.route('/crear', methods = ['POST'])
@token_required(user_type='admin')
def create_empleado():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    cargo = data['cargo_id']
    if cargo == 1:
        current_app.logger.warning('No puedes asignar el cargo con id 1')
        return jsonify({'message':'No puedes asignar el cargo_id=1'}),400
    
    fecha_nacimiento_str = data['fecha_nacimiento']
    fecha_nacimiento = datetime.strptime(fecha_nacimiento_str, '%d-%m-%Y')
    fecha_nacimiento_mysql = fecha_nacimiento.strftime('%Y-%m-%d')
    fecha_ingreso_avs_str = data['fecha_ingreso_avs']
    fecha_ingreso_avs = datetime.strptime(fecha_ingreso_avs_str, '%d-%m-%Y')
    fecha_ingreso_avs_mysql = fecha_ingreso_avs.strftime('%Y-%m-%d')

    empleado = Empleado(nombre = data['nombre'],
                        alias = data['alias'],
                        telefono = data['telefono'],
                        correo = data['correo'],
                        fecha_nacimiento = fecha_nacimiento_mysql,
                        activo = data['activo'],
                        cargo_id = cargo,
                        fecha_ingreso_avs = fecha_ingreso_avs_mysql,
                        talla_superior = data['talla_superior'],
                        talla_inferior = data['talla_inferior'],
                        contraseña = None
                        )
    db.session.add(empleado)
    db.session.commit()
    
    current_app.logger.info(f'Empleado con id {empleado.id} creado.')
    return jsonify({'message':'Empleado creado con exito', 'empleado':empleado.serialize()}), 201


@bp.route('/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def get_empleado(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado = Empleado.query.get(id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    current_app.logger.info(f'Empleado con id {id} obtenido.')
    return jsonify(empleado.serialize())


@bp.route('/<int:id>', methods = ['PUT', 'PATCH'])
@token_required(user_type='admin')
def edit_empleado(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()
    empleado = Empleado.query.get(id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    historiales = Historial.query.filter_by(empleado_id=empleado.id).all()
    if empleado.activo is True:
        data = request.get_json()
        if 'nombre' in data:
            empleado.nombre = data['nombre']
            if historiales:
                for historial in historiales:
                    historial.nombre_empleado = data['nombre']
        if 'alias' in data:
            empleado.alias = data['alias']
            if historiales:
                for historial in historiales:
                    historial.alias = data['alias']
        if 'telefono' in data:
            empleado.telefono = data['telefono']
        if 'correo' in data:
            empleado.correo = data['correo']
        if 'fecha_nacimiento' in data:
            fecha_nacimiento_str = data['fecha_nacimiento']
            fecha_nacimiento = datetime.strptime(fecha_nacimiento_str, '%d-%m-%Y')
            fecha_nacimiento_mysql = fecha_nacimiento.strftime('%Y-%m-%d')
            empleado.fecha_nacimiento = fecha_nacimiento_mysql
        if 'activo' in data:
            empleado.activo = data['activo']
            if empleado.activo is False:
                historiales = Historial.query.filter_by(empleado_id=empleado.id).all()
                proyectos_afectados = set()
                if historiales:
                    for historial in historiales:
                        historial.fecha_egreso = ahora
                for proyecto_id in proyectos_afectados:
                    proyecto_afectado = Proyecto.query.get(proyecto_id)
                    if proyecto_afectado:
                        proyecto_afectado.actualizar_empleados()
        if 'cargo_id' in data:
            cargo = data['cargo_id']
            if cargo == 1:
                current_app.logger.warning('No puedes asignar el cargo con id 1')
                return jsonify({'message':'No puedes asignar el cargo_id=1'}),400
            empleado.cargo_id = cargo
        if 'fecha_ingreso_avs' in data:
            fecha_ingreso_avs_str = data['fecha_ingreso_avs']
            fecha_ingreso_avs = datetime.strptime(fecha_ingreso_avs_str, '%d-%m-%Y')
            fecha_ingreso_avs_mysql = fecha_ingreso_avs.strftime('%Y-%m-%d')
            empleado.fecha_ingreso_avs = fecha_ingreso_avs_mysql
        if 'talla_superior' in data:
            empleado.talla_superior = data['talla_superior']
        if 'talla_inferior' in data:
            empleado.talla_inferior = data['talla_inferior']
        if 'password' in data:
            current_app.logger.warning('No puedes asignar la contraseña del empleado')
            return jsonify({'message':'No puedes asignar la contraseña del empleado'}),400
    else:
        data = request.get_json()
        if 'activo' in data:
            empleado.activo = data['activo']
            if empleado.activo is False:
                historiales = Historial.query.filter_by(empleado_id=empleado.id).all()
                proyectos_afectados = set()
                for historial in historiales:
                    historial.fecha_egreso = ahora
                    proyectos_afectados.add(historial.proyecto_id)
                for proyecto_id in proyectos_afectados:
                    proyecto_afectado = Proyecto.query.get(proyecto_id)
                    if proyecto_afectado:
                        proyecto_afectado.actualizar_empleados()
        else:
            current_app.logger.warning('Solo puedes editar el estado de un empleado inactivo')
            return jsonify({'message':'Solo puedes editar el estado de un empleado inactivo'}), 404

    db.session.commit()

    current_app.logger.info(f'Empleado con id {id} editado con exito.')
    return jsonify({'message':'Empleado actualizado con exito'})


@bp.route('/<int:id>', methods=['DELETE'])
@token_required(user_type='admin')
def delete_empleado(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado = Empleado.query.get(id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    historial = Historial.query.filter_by(empleado_id=empleado.id).first()
    if historial:
        empleado.activo = False
        current_app.logger.info(f'Se desactivo al empleado con id {id}')
        return jsonify({'message':'Se desactivo el empleado'}), 204
    else:
        db.session.delete(empleado)
        db.session.commit()
        current_app.logger.info(f'Empleado con id {id} eliminado con exito')
        return jsonify({'message':'Empleado eliminado con exito'})


@bp.route('/getEmpleadosByIdProyecto/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def get_empleados_by_proyecto(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    empleados = db.session.query(Empleado).join(Historial).filter(Historial.proyecto_id == id).distinct(Empleado.id).all()
    if len(empleados) > 0:
        serialized_empleados = [empleado.serialize() for empleado in empleados]
        current_app.logger.info(f'Empleados encontrados en proyecto con id {id}')
        return jsonify({'empleados':serialized_empleados})
    else:
        current_app.logger.warning(f'Ningun empleado encontrado en proyecto con id {id}')
        return jsonify({'message':'Ningún empleado en este proyecto'}), 400


@bp.route('/getActiveEmpleadosByIdProyecto/<int:id>', methods=['GET'])
@token_required(user_type='admin')
def get_active_empleados_by_proyecto(id):
    current_app.logger.info(f'Acceso al endpoint: {request.url_rule.endpoint}.')
    ahora = ahora_mx()

    proyecto = Proyecto.query.get(id)
    if not proyecto or proyecto.activo is False:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado o ya finalizado')
        return jsonify({'message': 'Proyecto no encontrado o ya finalizado'}), 400

    base = (Empleado.query
            .join(Historial, Empleado.id == Historial.empleado_id)
            .filter(Historial.proyecto_id == proyecto.id)
            .filter(Empleado.activo.is_(True)))

    # Trabajando hoy: ya entraron y todavía no salen
    empleados = (base
                 .filter(or_(Historial.fecha_ingreso <= ahora, Historial.fecha_ingreso.is_(None)))
                 .filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso.is_(None)))
                 .distinct().all())

    # Programados: su ingreso es a futuro (reemplazos que el cliente ya dejó agendados)
    programados = (base
                   .filter(Historial.fecha_ingreso > ahora)
                   .distinct().all())

    ids_actuales = {e.id for e in empleados}
    programados = [e for e in programados if e.id not in ids_actuales]

    current_app.logger.info(
        f'Proyecto {id}: {len(empleados)} empleados activos, {len(programados)} programados')

    return jsonify({
        'empleados': [e.serialize() for e in empleados],
        'empleados_programados': [e.serialize() for e in programados]
    }), 200
    

@bp.route('/addEmpleadosToProyecto/<int:id>', methods=['PUT', 'PATCH'])
@token_required(user_type='admin')
def add_empleados_to_proyecto(id):
    current_app.logger.info(f'Acceso al endpoint: {request.url_rule.endpoint}.')
    ahora = ahora_mx()

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        return jsonify({'message': 'Proyecto no encontrado'}), 404
    if proyecto.vigencia():
        return jsonify({'message': 'El proyecto ha finalizado'}), 400

    data = request.get_json() or {}
    for campo in ('empleado_ids', 'cargo_ids', 'cambios', 'sueldos'):
        if campo not in data:
            return jsonify({'error': 'Faltan empleado_ids, cargo_ids, cambios o sueldos'}), 400

    empleado_ids = data['empleado_ids']
    cargo_ids = data['cargo_ids']
    cambios = data['cambios']
    sueldos = data['sueldos']
    n = len(empleado_ids)
    segmento_ids = data.get('segmento_ids') or [[0]] * n
    tipo_sueldos = data.get('tipo_sueldos') or [None] * n
    turnos = data.get('turnos') or [TURNO_DEFAULT] * n

    if not (len(cargo_ids) == len(cambios) == len(sueldos) == len(segmento_ids)
            == len(tipo_sueldos) == len(turnos) == n):
        return jsonify({'error': 'Las listas enviadas no tienen la misma longitud'}), 400

    segmentos_validos = {s.id for s in proyecto.segmentos}
    proyectos_afectados = set()
    vacantes_generadas = []

    try:
        for empleado_id, cargo_id, cambio, sueldo, segs, tipo_sueldo, turno in zip(
                empleado_ids, cargo_ids, cambios, sueldos, segmento_ids, tipo_sueldos, turnos):

            empleado = Empleado.query.filter_by(id=empleado_id, activo=True).first()
            if not empleado:
                db.session.rollback()
                return jsonify({'message': f'El empleado con id {empleado_id} no está activo o no existe'}), 400

            if cargo_id == 1:
                db.session.rollback()
                return jsonify({'message': 'No puedes asignar el cargo Encargado de proyecto'}), 400

            turno = normalizar_turno(turno)

            fecha_ingreso_nueva = calcular_fecha_ingreso_nueva(proyecto, segs, segmentos_validos, ahora)
            if fecha_ingreso_nueva is None:
                db.session.rollback()
                return jsonify({'message': f'Los segmentos enviados para el empleado {empleado_id} ya finalizaron'}), 400

            # El cambio va primero: libera las plazas que deja para que la validación de
            # traslapes vea el hueco y no rechace su propio movimiento.
            if quiere_cambio(cambio):
                # A día completo, igual que el ingreso que se va a crear: así, a quien se
                # mueve el mismo día en que entró se le borra la plaza anterior en lugar de
                # dejarle un rango invertido.
                fecha_corte = max(fecha_ingreso_nueva, inicio_del_dia(ahora))
                vacantes = programar_salidas_por_cambio(empleado, proyecto, fecha_corte, ahora,
                                                        cargo_destino_id=cargo_id,
                                                        turno_destino=turno)
                vacantes_generadas.extend(vacantes)
                proyectos_afectados.update(v.proyecto_id for v in vacantes)

            crear_historiales_en_proyecto(empleado, proyecto, cargo_id, sueldo, tipo_sueldo,
                                          segs, segmentos_validos, ahora, turno=turno)
            empleado.cargo_id = cargo_id

        db.session.flush()
        proyecto.actualizar_empleados()
        for pid in proyectos_afectados:
            anterior = Proyecto.query.get(pid)
            if anterior:
                anterior.actualizar_empleados()
        db.session.commit()

    except ValueError as e:
        db.session.rollback()
        current_app.logger.warning(str(e))
        return jsonify({'message': str(e)}), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception(f'Error al agregar empleados al proyecto {id}')
        return jsonify({'message': 'Error interno al asignar empleados'}), 500

    pendientes = [v.serialize() for v in vacantes_generadas if v.estado == 'pendiente']
    return jsonify({
        'message': 'Empleados agregados al proyecto',
        'proyecto': proyecto.serialize(),
        'hay_vacantes_programadas': len(pendientes) > 0,   # <- la bandera para el frontend
        'vacantes_programadas': pendientes,
    })


@bp.route('/getActiveEmpleados', methods = ['GET'])
@token_required(user_type='admin')
def get_active_empleados():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleados = Empleado.query.filter_by(activo=True).order_by(asc(Empleado.nombre)).all()
    if len(empleados) > 0:
        serialized_empleados = [empleado.serialize() for empleado in empleados]
        current_app.logger.info('Empleados encontrados')
        return jsonify({'empleados':serialized_empleados})
    else:
        current_app.logger.warning('Ningun empleado activo')
        return jsonify({'message':'Ningún empleado activo'}), 400


@bp.route('/getActiveEmpleadosNotInAProject/<int:id>', methods = ['POST'])
@token_required(user_type='admin')
def get_active_empleados_not_in_a_project(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message': 'Proyecto no encontrado'}), 400
    
    data = request.get_json() or {}

    try:
        turno = normalizar_turno(data.get('turno'), default=None)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    # "No está en el proyecto" ahora significa "no ocupa esa plaza": alguien del turno
    # matutino sigue siendo candidato para el nocturno, y viceversa.
    ocupa_plaza = [
        Historial.proyecto_id == proyecto.id,
        or_(
            Historial.fecha_egreso == None,  # No ha egresado aún
            Historial.fecha_egreso >= ahora  # Fecha de egreso es futura
        )
    ]
    if turno is not None:
        ocupa_plaza.append(Historial.turno == turno)
    if 'cargo_id' in data:
        ocupa_plaza.append(Historial.cargo_id == data['cargo_id'])

    empleados_no_en_proyecto = db.session.query(Empleado).filter(
    Empleado.activo == True,
    ~Empleado.historial.any(and_(*ocupa_plaza))
    ).order_by(Empleado.nombre.asc()).all()

    if empleados_no_en_proyecto:
        empleados_no_en_proyecto_serializados = [empleado.serialize() for empleado in empleados_no_en_proyecto]
        if 'cargo_id' in data:
            cargo_id = data['cargo_id']
            filtros_cargo = [
                Historial.proyecto_id == proyecto.id,
                Historial.cargo_id == cargo_id,
                or_(
                    Historial.fecha_egreso >= ahora,
                    Historial.fecha_egreso.is_(None)
                ),
                Empleado.activo == True
            ]
            if turno is not None:
                filtros_cargo.append(Historial.turno == turno)
            empleados_en_proyecto_con_cargo = Empleado.query.join(
                                                Historial, Empleado.id == Historial.empleado_id
                                            ).filter(*filtros_cargo).distinct().all()
            if empleados_en_proyecto_con_cargo:
                empleados_en_proyecto_serializados = [empleado.serialize() for empleado in empleados_en_proyecto_con_cargo]
                current_app.logger.info('Empleados encontrados')
                return jsonify({'empleados_en_proyecto': empleados_en_proyecto_serializados, 'empleados_no_en_proyecto': empleados_no_en_proyecto_serializados}),200
        current_app.logger.info('Empleados encontrados')
        return jsonify({'empleados_no_en_proyecto': empleados_no_en_proyecto_serializados}), 200
    else:
        current_app.logger.warning('No hay empleados fuera de ese proyecto')
        return jsonify({'message': 'NO hay empleados fuera de ese proyecto'}), 400
    

@bp.route('/getAvailableEmployees', methods=['GET'])
@token_required(user_type='admin')
def obtener_empleados_sin_proyecto():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()
    # Subconsulta para obtener empleados que tienen algún proyecto activo (fecha_egreso es None o en el futuro)
    subconsulta = db.session.query(Historial.empleado_id).filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None)).subquery()

    # Consulta principal para obtener los empleados que no están en la subconsulta anterior
    empleados_sin_proyecto = Empleado.query.filter(~Empleado.id.in_(subconsulta)).all()
    if not empleados_sin_proyecto:
        current_app.logger.warning('Ningun empleado disponible')
        return jsonify({'message':'Ningún empleado disponible'}), 400

    resultado = [empleado.serialize() for empleado in empleados_sin_proyecto]
    current_app.logger.info('Empleados encontrados')
    return jsonify({"empleados":resultado})


@bp.route('/getCargos/<int:empleado_id>', methods=['GET'])
@token_required(user_type='admin')
def get_historial_cargos_empleado(empleado_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado = Empleado.query.get_or_404(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400
    historiales = Historial.query.filter_by(empleado_id=empleado.id).all()
    cargos_historial = [historial.cargo.serialize() for historial in historiales]

    current_app.logger.info('Historial de cargos encontrados')
    return jsonify(cargos_historial)


@bp.route('/setCalification', methods=['POST'])
@token_required(user_type='admin')
def set_calification():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    proyecto_id = data.get('proyecto_id')
    calificacion = data.get('calificacion')
    # Opcionales: acotan la calificación a una sola plaza del empleado en el proyecto.
    cargo_id = data.get('cargo_id')
    turno = data.get('turno')
    
    if not empleado_id or not proyecto_id or calificacion is None:
        current_app.logger.warning('Faltan datos necesarios')
        return jsonify({'error': 'Faltan datos necesarios'}), 400
    
    proyecto = Proyecto.query.get_or_404(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 400
    
    empleado = Empleado.query.get_or_404(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400

    try:
        turno = normalizar_turno(turno, default=None)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    query = Historial.query.filter_by(empleado_id=empleado_id, proyecto_id=proyecto_id)
    if cargo_id is not None:
        query = query.filter(Historial.cargo_id == cargo_id)
    if turno is not None:
        query = query.filter(Historial.turno == turno)
    historiales = query.all()

    if not historiales:
        current_app.logger.warning(f'No hay historiales para el empleado {empleado_id} en el proyecto {proyecto_id}')
        return jsonify({'error': 'No hay registros de ese empleado en ese proyecto'}), 404
    
    for historial in historiales:
        historial.calificacion = calificacion

    db.session.commit()
    current_app.logger.info('Calificacion seteada')
    return jsonify({'message': 'Calificación seteada'}), 200


@bp.route('/setSalary', methods=['POST'])
@token_required(user_type='admin')
def set_salary():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    proyecto_id = data.get('proyecto_id')
    sueldo = data.get('sueldo')
    # Opcionales: el sueldo suele variar entre turnos, así que se puede acotar la plaza.
    cargo_id = data.get('cargo_id')
    turno = data.get('turno')
    
    if not empleado_id or not proyecto_id or sueldo is None:
        current_app.logger.warning('Faltan datos necesarios')
        return jsonify({'error': 'Faltan datos necesarios'}), 400
    
    proyecto = Proyecto.query.get_or_404(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 400
    
    empleado = Empleado.query.get_or_404(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400

    try:
        turno = normalizar_turno(turno, default=None)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    query = Historial.query.filter_by(empleado_id=empleado_id, proyecto_id=proyecto_id)
    if cargo_id is not None:
        query = query.filter(Historial.cargo_id == cargo_id)
    if turno is not None:
        query = query.filter(Historial.turno == turno)
    historiales = query.all()

    if not historiales:
        current_app.logger.warning(f'No hay historiales para el empleado {empleado_id} en el proyecto {proyecto_id}')
        return jsonify({'error': 'No hay registros de ese empleado en ese proyecto'}), 404
    
    for historial in historiales:
        historial.sueldo = sueldo

    db.session.commit()
    current_app.logger.info('Sueldo seteado')
    return jsonify({'message': 'Sueldo seteado'}), 200


@bp.route('/eliminarEmpleadoDeUnProyecto', methods = ['POST'])
@token_required(user_type='admin')
def delete_employee_of_a_project():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.') 

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    proyecto_id = data.get('proyecto_id')
    # Opcionales: acotan el borrado a una sola plaza cuando el empleado tiene
    # varias asignaciones en el proyecto (otro cargo u otro turno).
    cargo_id = data.get('cargo_id')
    turno = data.get('turno')

    empleado = Empleado.query.get_or_404(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400
    
    proyecto = Proyecto.query.get_or_404(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 400

    try:
        turno = normalizar_turno(turno, default=None)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    query = Historial.query.filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id)
    if cargo_id is not None:
        query = query.filter(Historial.cargo_id == cargo_id)
    if turno is not None:
        query = query.filter(Historial.turno == turno)
    historiales = query.all()

    if not historiales:
        current_app.logger.warning(f'No hay historiales para el empleado {empleado_id} en el proyecto {proyecto_id}')
        return jsonify({'error': 'No hay registros de ese empleado en ese proyecto'}), 404

    ids_a_borrar = {h.id for h in historiales}
    restantes = (Historial.query
                 .filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id)
                 .filter(~Historial.id.in_(ids_a_borrar))
                 .count())

    try:
        # Si este empleado llegó aquí por un cambio, se deshace todo lo que provocó.
        # Sólo aplica si sale por completo del proyecto: si le queda otra plaza, el
        # movimiento que lo trajo sigue siendo válido.
        proyectos_tocados = set() if restantes else revertir_movimiento(empleado, proyecto)

        # Si este empleado ERA el reemplazo de una vacante, esa vacante vuelve a abrirse
        cubiertas = VacanteProgramada.query.filter_by(
            proyecto_id=proyecto.id, empleado_entrante_id=empleado.id, estado='cubierta').all()
        for vacante in cubiertas:
            if (vacante.historial_cobertura_id is not None
                    and vacante.historial_cobertura_id not in ids_a_borrar):
                continue                      # esa cobertura era de otra plaza, sigue en pie
            vacante.estado = 'pendiente'
            vacante.empleado_entrante_id = None
            vacante.historial_cobertura_id = None

        for historial in historiales:
            db.session.delete(historial)

        db.session.flush()
        for pid in proyectos_tocados:
            afectado = Proyecto.query.get(pid)
            if afectado:
                afectado.actualizar_empleados()
        proyecto.actualizar_empleados()
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception(f'Error al eliminar empleado {empleado_id} del proyecto {proyecto_id}')
        return jsonify({'message': 'Error interno'}), 500

    return jsonify({'message': 'Historiales eliminados'}), 200
    

@bp.route('/bajaEmpleadoDeUnProyecto', methods = ['POST'])
@token_required(user_type='admin')
def baja_employee_of_a_project():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.') 

    ahora = ahora_mx()

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    proyecto_id = data.get('proyecto_id')
    # Opcionales: acotan la baja a una sola plaza del empleado en el proyecto.
    cargo_id = data.get('cargo_id')
    turno = data.get('turno')

    empleado = Empleado.query.get_or_404(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400
    
    proyecto = Proyecto.query.get_or_404(proyecto_id)
    if not proyecto or proyecto.activo == False:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado o ya finalizado')
        return jsonify({'message':'Proyecto no encontrado o ya finalizado'}), 400

    try:
        turno = normalizar_turno(turno, default=None)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    if Historial.query.filter_by(empleado_id=empleado.id,proyecto_id =proyecto.id, cargo_id=1).filter(Historial.fecha_egreso >= ahora).first():
        current_app.logger.info('No puedes dar de baja a un encargado')
        return jsonify({'message': 'No puedes dar de baja a un encargado'}), 404

    query = (Historial.query
             .filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id)
             .filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None)))
    if cargo_id is not None:
        query = query.filter(Historial.cargo_id == cargo_id)
    if turno is not None:
        query = query.filter(Historial.turno == turno)
    historiales_futuros = query.all()

    if not historiales_futuros:
        current_app.logger.warning(f'No hay historiales futuros para el empleado {empleado_id} en el proyecto {proyecto_id}')
        return jsonify({'error': 'No hay historiales futuros de ese empleado en ese proyecto'}), 404
    
    for historial in historiales_futuros:
        db.session.delete(historial)
    
    proyecto.actualizar_empleados()
    db.session.commit()
    current_app.logger.info(f'Empleado {empleado_id} dado de baja del proyecto {proyecto_id} ')
    return jsonify({'message': 'Empleado dado de baja'}), 200


@bp.route('/egresoEmpleadoDeUnProyecto', methods=['POST'])
@token_required(user_type='admin')
def egreso_empleado_de_un_proyecto():
    """Cierra la participación activa en un proyecto (fecha_egreso=ahora), sin borrar historial."""
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    proyecto_id = data.get('proyecto_id')
    # Opcionales: acotan el egreso a una sola plaza del empleado en el proyecto.
    cargo_id = data.get('cargo_id')
    turno = data.get('turno')
    empleado = Empleado.query.get_or_404(empleado_id)
    proyecto = Proyecto.query.get_or_404(proyecto_id)
    if not proyecto.activo:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no activo o finalizado')
        return jsonify({'message': 'Proyecto no encontrado o ya finalizado'}), 400
    try:
        turno = normalizar_turno(turno, default=None)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    if Historial.query.filter_by(
        empleado_id=empleado.id, proyecto_id=proyecto.id, cargo_id=1,
    ).filter(Historial.fecha_egreso >= ahora).first():
        current_app.logger.info('No puedes registrar egreso de un encargado con este endpoint')
        return jsonify({'message': 'No puedes registrar egreso de un encargado de proyecto'}), 404
    query = Historial.query.filter_by(
        empleado_id=empleado.id, proyecto_id=proyecto.id,
    ).filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso.is_(None)))
    if cargo_id is not None:
        query = query.filter(Historial.cargo_id == cargo_id)
    if turno is not None:
        query = query.filter(Historial.turno == turno)
    historiales_activos = query.all()
    if not historiales_activos:
        current_app.logger.warning(
            f'No hay historiales activos para empleado {empleado_id} en proyecto {proyecto_id}',
        )
        return jsonify({'error': 'No hay historiales activos de ese empleado en ese proyecto'}), 404
    actualizados = 0
    for historial in historiales_activos:
        if historial.cargo_id == 1:
            continue
        historial.fecha_egreso = ahora
        actualizados += 1
    if actualizados == 0:
        return jsonify({'message': 'No se actualizó ningún historial (posible encargado de proyecto)'}), 404
    proyecto.actualizar_empleados()
    db.session.commit()
    current_app.logger.info(
        f'Egreso registrado: empleado {empleado_id}, proyecto {proyecto_id}, '
        f'{actualizados} historial(es) actualizado(s)',
    )
    return jsonify({
        'message': 'Egreso registrado en el proyecto',
        'historiales_actualizados': actualizados,
    }), 200


@bp.route('/getAllEmpleados', methods = ['GET'])
@token_required(user_type='admin')
def get_all_empleados():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    empleados = Empleado.query.order_by(asc(Empleado.nombre)).all()
    if len(empleados) <= 0:
        current_app.logger.warning('Ningun empleado encontrado')
        return jsonify({'message':'Ningun empleado encontrado'}), 400
    else:
        empleados_serializados = [empleado.serialize() for empleado in empleados]
        current_app.logger.info('Empleados encontrados')
        return jsonify({'empleados':empleados_serializados})
    

@bp.route('/encargadoProyecto', methods = ['POST'])
@token_required(user_type='admin')
def encargado_proyectos():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    fecha_inicio_str = data['fecha_inicio']
    fecha_fin_str = data['fecha_fin']

    if not empleado_id or not fecha_inicio_str or not fecha_fin_str:
        current_app.logger.warning('No se dio el empleado_id o la fecha de inicio o la fecha fin')
        return jsonify({'message':'No se mandaron todos los datos'}), 401
    
    
    fecha_inicio = datetime.strptime(fecha_inicio_str, '%d-%m-%Y')
    
    fecha_fin = datetime.strptime(fecha_fin_str, '%d-%m-%Y')
    
    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    encargado_proyecto = Historial.query.filter_by(empleado_id=empleado.id, cargo_id=1).filter(Historial.fecha_egreso >= ahora).distinct(Historial.proyecto_id).all()
    if encargado_proyecto:
        proyectos = []
        for historial in encargado_proyecto:
            proyecto = Proyecto.query.get(historial.proyecto_id)
            proyectos.append(proyecto)

        proyectos_cruzados = []
        for proyecto in proyectos:
            if fecha_fin < proyecto.fecha_inicio:
                continue
            elif fecha_inicio > proyecto.fecha_fin:
                continue
            else:
                proyectos_cruzados.append(proyecto)
                
        nombre_proyectos = ', '.join(
                proyecto.nombre for proyecto in proyectos_cruzados
                )
        current_app.logger.info(f'Empleado con id {empleado_id} es encargado de proyectos : {nombre_proyectos}')
        return jsonify({'proyectos': nombre_proyectos}),400
    else:
        current_app.logger.info(f'Empleado con id {empleado_id} no es encargado')
        return jsonify({'message':'OK'}),200


#Registro y login para encargados de proyecto
@bp.route('/login', methods = ['POST'])
def login():
        endpoint = request.url_rule.endpoint
        current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
        
        auth = request.get_json()
        email = auth.get('email')
        contraseña = auth.get('contraseña')

        #VALIDACION DE DATOS
        empleado = Empleado.query.filter(Empleado.correo == email).first()

        if not empleado:
            current_app.logger.warning(f'Empleado con correo {email} no existe.')
            return jsonify({'message':'Empleado no encontrado'}), 404

        if empleado.contraseña == None:
            current_app.logger.warning(f'Empleado con correo {email} sin registrar.')
            return jsonify({'message':'Empleado sin registrar'}), 403

        if not check_password_hash(empleado.contraseña, contraseña):
            current_app.logger.warning(f'La contraseña no coincide con la contraseña del empleado con id {empleado.id}.')
            return jsonify({'message':'Password incorrect'}), 402
        
        # Codificar el token JWT
        
        token = jwt.encode(
            {'id': empleado.id, 'email': email, 'tipo': 'encargado'},
            current_app.config['JWT_SECRET_KEY_ENCARGADOS'],
            algorithm='HS256'
        )
        
        current_app.logger.info(f'Inicio de sesion exitoso. Id {id}')
        return jsonify({'token': token, 'nombre':empleado.nombre})


@bp.route('/register', methods = ['POST'])
def register():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()

    id         = data.get('id')
    email      = data.get('email')
    contraseña = data.get('contraseña')

    if not all([id, contraseña, email]):
        current_app.logger.warning('Campos faltantes en el registro: id=%s, contraseña=%s', id, contraseña, email)
        return jsonify({'message': 'Todos los campos son obligatorios'}), 400

    empleado = Empleado.query.get(id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message': 'Empleado no encontrado'}), 400

    if empleado.contraseña != None:
        current_app.logger.warning(f'Empleado con id {id} ya registrado')
        return jsonify({'message': 'Empleado ya registrado'}), 400

    hashed_password = generate_password_hash(contraseña)
    empleado.contraseña = hashed_password
    empleado.correo = email

    db.session.commit()
    current_app.logger.info(f'Empleado con id {id} registrado')
    return jsonify({'message': 'Empleado registrado'}), 200


@bp.route('/recuperar_contrasena', methods=['POST'])
def recuperar_contrasena():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    data = request.get_json()
    correo = data['correo']
    
    if not correo:
        current_app.logger.warning('Email no dado.')
        return jsonify({'message': 'El correo electrónico es obligatorio'}), 400

    empleado = Empleado.query.filter_by(correo=correo).first()
    if not empleado:
        current_app.logger.warning(f'Correo {correo} no encontrado.')
        return jsonify({'message': 'Correo electrónico no encontrado'}), 404

    current_app.logger.info(f'Usuario con correo {correo} intentando recuperar contraseña.')
    token = generate_numeric_token()
    
    mexico_centro_tz = pytz.timezone('America/Mexico_City')
    fecha_expiracion = datetime.datetime.now(mexico_centro_tz) + datetime.timedelta(hours=1)

    token_recuperacion = TokenRecuperacion(token=token, email=correo, fecha_expiracion=fecha_expiracion)
    db.session.add(token_recuperacion)
    db.session.commit()

    msg = Message(
        'Recuperación de Contraseña',
        body=f'Utiliza el siguiente token para recuperar tu contraseña: {token}',
        sender=os.environ.get('MAIL_USERNAME'),
        recipients=[correo]
    )
    mail.send(msg)

    current_app.logger.warning(f'Token enviado al correo {correo}.')
    return jsonify({'message': 'Se ha enviado un token al correo electrónico'}), 200  


@bp.route('/restablecer_contrasena/<token>', methods=['POST'])
def restablecer_contrasena(token):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    nueva_contrasena = data['nueva_contraseña']

    if not nueva_contrasena:
        current_app.logger.warning('Nueva contraseña no dada.')
        return jsonify({'message': 'La nueva contraseña es obligatoria'}), 400

    token_recuperacion = TokenRecuperacion.query.filter_by(token=token).first()
    if not token_recuperacion or not token_recuperacion.is_valid():
        current_app.logger.warning(f'Token {token} invalido o expirado.')
        return jsonify({'message': 'Token inválido o expirado'}), 400

    empleado = Empleado.query.filter_by(correo=token_recuperacion.email).first()
    current_app.logger.info(f'Buscando usuario con email {token_recuperacion.email}.')
    if not empleado:
        current_app.logger.warning(f'Empleado con email {token_recuperacion.email} no encontrado.')
        return jsonify({'message': 'Empleado no encontrado'}), 404

    hashed_password = generate_password_hash(nueva_contrasena)
    empleado.contraseña = hashed_password
    db.session.commit()

    db.session.delete(token_recuperacion)
    db.session.commit()

    current_app.logger.info(f'Contraseña actualizada con exito.')
    return jsonify({'message': 'Contraseña actualizada con éxito'}), 200


@bp.route('/getTotalSalary', methods = ['POST'])
@token_required(user_type='admin')
def get_total_salary():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    mexico_centro_tz = pytz.timezone('America/Mexico_City')

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    fecha_inicio_str = data['fecha_inicio']
    fecha_fin_str = data['fecha_fin']

    if not empleado_id or not fecha_inicio_str or not fecha_fin_str:
        current_app.logger.warning('No se dio el empleado_id o la fecha de inicio o la fecha fin')
        return jsonify({'message':'No se mandaron todos los datos'}), 401
    
    rango_inicio = datetime.strptime(fecha_inicio_str, '%d-%m-%Y')
    
    rango_fin = datetime.strptime(fecha_fin_str, '%d-%m-%Y')
    
    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}),404
    
    historial = Historial.query.filter(
        Historial.empleado_id == empleado_id,
        Historial.fecha_ingreso <= rango_fin,
        ((Historial.fecha_egreso >= rango_inicio) | (Historial.fecha_egreso == None))
    ).all()

    salario_total = Decimal('0.0')

    for registro in historial:
        if registro.tipo_sueldo is not None and registro.sueldo is not None:
            calc_inicio = max(registro.fecha_ingreso, rango_inicio)

            registro_fin = registro.fecha_egreso if registro.fecha_egreso else datetime.now()
            calc_fin = min(registro_fin, rango_fin)

            delta = calc_fin - calc_inicio
            dias_en_rango = delta.days + 1 #Para incluir el primer dia
            
            if dias_en_rango <= 0:
                continue

            sueldo = Decimal(str(registro.sueldo))
            tipo = registro.tipo_sueldo.lower() if registro.tipo_sueldo else 'diario'

            if 'mensual' in tipo:
                sueldo_diario = sueldo / Decimal('30')
            elif 'quincenal' in tipo:
                sueldo_diario = sueldo / Decimal('15')
            elif 'semanal' in tipo:
                sueldo_diario = sueldo / Decimal('7')
            else:
                sueldo_diario = sueldo

            salario_total += (sueldo_diario * Decimal(str(dias_en_rango)))
            
        else:
            current_app.logger.warning(f'No todos los registros tienen sueldo o tipo de sueldo')
            return jsonify({'message':'No todos los registros tienen sueldo o tipo de sueldo'}),404
        
    return {
            "costo_total": float(round(salario_total, 2)) 
            }


@bp.route('/getActiveEmpleadosInActiveProyectos', methods = ['GET'])
@token_required(user_type='admin')
def get_active_empleados_in_active_proyecto():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    # Traer historiales donde el proyecto esté activo y el empleado no tenga fecha de egreso
    historiales = Historial.query\
        .join(Proyecto, Historial.proyecto_id == Proyecto.id)\
        .join(Empleado, Historial.empleado_id == Empleado.id)\
        .filter(
            Proyecto.activo == True,
            Empleado.activo == True,
            or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None),
        ).all()

    # Evitar empleados duplicados si están en más de un proyecto activo
    empleados_vistos = set()
    empleados = []
    for h in historiales:
        if h.empleado_id not in empleados_vistos:
            empleados_vistos.add(h.empleado_id)
            empleados.append(h.empleado.serialize())

    current_app.logger.info(f'Empleados encontrados')
    return jsonify({'empleados': empleados}), 200


@bp.route('/setCalificationManual', methods=['POST'])
@token_required(user_type='admin')
def set_calification_manual():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    calificacion = data.get('calificacion')
    
    if not empleado_id or calificacion is None:
        current_app.logger.warning('Faltan datos necesarios')
        return jsonify({'error': 'Faltan datos necesarios'}), 400
    
    empleado = Empleado.query.get_or_404(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 400
    
    historial = (Historial.query
                         .filter(Historial.empleado_id == empleado.id)
                         .order_by(case((Historial.fecha_egreso.is_(None), 1), else_=0),
                                   Historial.fecha_egreso.desc(),
                                   Historial.id.desc())
                         .first())

    if not historial:
        current_app.logger.warning(f'No hay historiales para el empleado {empleado_id}')
        return jsonify({'error': 'No hay historiales para ese empleado'}), 404
    
    
    historial.calificacion = None
    historial.calificacion = calificacion

    db.session.commit()
    current_app.logger.info('Calificacion cambiada')
    return jsonify({'message': 'Calificación cambiada'}), 200


@bp.route('/<int:id>/repartirEnSegmentos', methods=['POST'])
@token_required(user_type='admin')
def repartir_en_segmentos(id):
    current_app.logger.info(f'Acceso al endpoint: {request.url_rule.endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        return jsonify({'message': 'Proyecto no encontrado'}), 404

    segmentos = sorted(proyecto.segmentos, key=lambda s: s.fecha_inicio)
    if not segmentos:
        return jsonify({'message': 'El proyecto no tiene segmentos'}), 400
    segs_por_id = {s.id: s for s in segmentos}

    historiales = Historial.query.filter(Historial.proyecto_id == proyecto.id).all()
    if not historiales:
        return jsonify({'message': 'El proyecto no tiene empleados asignados',
                        'empleados_afectados': 0}), 200

    # Una asignación = misma persona, mismo cargo, mismo turno
    grupos = {}
    for h in historiales:
        grupos.setdefault((h.empleado_id, h.cargo_id, h.turno), []).append(h)

    afectados, creados_total, sin_tramos = 0, 0, []
    try:
        for (empleado_id, cargo_id, turno), grupo in grupos.items():
            ya_cubiertos = {h.segmento_id for h in grupo if h.segmento_id is not None}
            completos = [h for h in grupo if h.segmento_id is None]

            # Límites reales de la persona. Se infieren comparando cada registro
            # contra las fechas de SU segmento: si no coinciden, hubo un recorte.
            lim_ini, lim_fin = proyecto.fecha_inicio, proyecto.fecha_fin
            for h in grupo:
                seg = segs_por_id.get(h.segmento_id)
                ref_ini = seg.fecha_inicio if seg else proyecto.fecha_inicio
                ref_fin = seg.fecha_fin if seg else proyecto.fecha_fin
                if h.fecha_ingreso and ref_ini and h.fecha_ingreso > ref_ini:
                    lim_ini = max(lim_ini, h.fecha_ingreso) if lim_ini else h.fecha_ingreso
                if h.fecha_egreso and ref_fin and h.fecha_egreso < ref_fin:
                    lim_fin = min(lim_fin, h.fecha_egreso) if lim_fin else h.fecha_egreso

            # Una salida programada borró los segmentos posteriores (caso 3), así que
            # no deja rastro en los registros que quedan: hay que leer la vacante.
            vacante = (VacanteProgramada.query
                       .filter(VacanteProgramada.proyecto_id == proyecto.id,
                               VacanteProgramada.cargo_id == cargo_id,
                               VacanteProgramada.turno == turno,
                               VacanteProgramada.empleado_saliente_id == empleado_id,
                               VacanteProgramada.estado != 'descartada')
                       .order_by(VacanteProgramada.fecha_disponible.asc())
                       .first())
            if vacante:
                corte = fin_del_dia(vacante.fecha_disponible - timedelta(days=1))
                lim_fin = min(lim_fin, corte) if lim_fin else corte

            modelo = completos[0] if completos else grupo[0]
            nuevos = []
            for seg in segmentos:
                if seg.id in ya_cubiertos:
                    continue                      # ya está asignado, no se duplica
                ini = max(seg.fecha_inicio, lim_ini) if lim_ini else seg.fecha_inicio
                fin = min(seg.fecha_fin, lim_fin) if lim_fin else seg.fecha_fin
                if ini and fin and ini > fin:
                    continue                      # el segmento cae fuera de su rango
                nuevo = create_historial(
                    modelo.empleado_id, modelo.nombre_empleado, modelo.alias,
                    proyecto.id, proyecto.nombre, cargo_id, modelo.nombre_cargo,
                    ini, fin, None, modelo.sueldo, seg.id, modelo.tipo_sueldo,
                    commit=False)
                nuevo.turno = turno
                nuevos.append(nuevo)

            if not nuevos:
                if completos:
                    sin_tramos.append(modelo.nombre_empleado)   # no se le borra nada
                continue

            # La calificación viaja al último tramo, solo al partir el registro completo
            if completos and modelo.calificacion is not None:
                nuevos[-1].calificacion = modelo.calificacion

            db.session.flush()

            for h in completos:
                VacanteProgramada.query.filter_by(historial_origen_id=h.id).update(
                    {'historial_origen_id': nuevos[0].id}, synchronize_session=False)
                VacanteProgramada.query.filter_by(historial_cobertura_id=h.id).update(
                    {'historial_cobertura_id': nuevos[0].id}, synchronize_session=False)
                db.session.delete(h)

            creados_total += len(nuevos)
            afectados += 1

        db.session.flush()
        proyecto.actualizar_empleados()
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception(f'Error al repartir en segmentos, proyecto {id}')
        return jsonify({'message': 'Error interno al repartir en segmentos'}), 500

    return jsonify({
        'message': f'{afectados} asignaciones actualizadas, {creados_total} registros creados',
        'empleados_afectados': afectados,
        'registros_creados': creados_total,
        'sin_segmento_compatible': sin_tramos,
        'proyecto': proyecto.serialize(),
    })