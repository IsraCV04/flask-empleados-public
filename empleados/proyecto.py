from flask import request, jsonify, Blueprint, current_app
from datetime import datetime
from sqlalchemy.orm import aliased
from .usuarios import token_required
from sqlalchemy import or_, and_,func
from .models import (Proyecto, Locacion, Empleado, Historial, Cargo, Asistencia, EmpleadoExento,
                     Segmento, ProyectoCargoSlot, VacanteProgramada, normalizar_turno)
from empleados import db
from decimal import Decimal
from .tiempo import ahora_mx, fin_del_dia, inicio_del_dia
from .empleado import (programar_salidas_por_cambio, create_historial,
                       validar_asignacion_disponible, quiere_cambio)
import json

bp =Blueprint('proyecto', __name__, url_prefix = '/proyecto')


@bp.route('/crear', methods = ['POST'])
@token_required(user_type='admin')
def create_proyecto():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    data = request.get_json()
    locacion_id = data['locacion_id']
    locacion = Locacion.query.get(locacion_id)
    if not locacion:
        current_app.logger.warning(f'Locacion con id {locacion_id} no encontrada')
        return jsonify({'message':'Esa locacion no existe'}),400
    
    encargado_id = data['empleado_id']
    encargado = Empleado.query.get(encargado_id)
    if not encargado:
        current_app.logger.warning(f'Empleado con id {encargado_id} no encontrado')
        return jsonify({'message':'Ese empleado no existe'}),400
    
    cargo = Cargo.query.get(1)
    
    fecha_inicio_str = data['fecha_inicio']
    fecha_inicio = datetime.strptime(fecha_inicio_str, '%d-%m-%Y')
    fecha_inicio_mysql = fecha_inicio.strftime('%Y-%m-%d')
    if 'fecha_fin' in data:
        fecha_fin_str = data['fecha_fin']   
        fecha_fin = datetime.strptime(fecha_fin_str, '%d-%m-%Y')
        fecha_fin = fecha_fin.replace(hour=23, minute=59, second=59)
        fecha_fin_mysql = fecha_fin.strftime('%Y-%m-%d %H:%M:%S')
        proyecto = Proyecto(nombre = data['nombre'],
                        empleado_id = encargado.id,
                        nombre_encargado = encargado.nombre,
                        fecha_inicio = fecha_inicio_mysql,
                        fecha_fin = fecha_fin_mysql,
                        locacion_id = locacion.id,
                        nombre_locacion = locacion.nombre,
                        empleados = None,
                        activo = data['activo'])
    else:
        proyecto = Proyecto(nombre = data['nombre'],
                        empleado_id = encargado.id,
                        nombre_encargado = encargado.nombre,
                        fecha_inicio = fecha_inicio_mysql,
                        fecha_fin = None,
                        locacion_id = locacion.id,
                        nombre_locacion = locacion.nombre,
                        empleados = None,
                        activo = data['activo'])

    db.session.add(proyecto)
    encargado.cargo_id = 1
    db.session.commit()
    
    if data['activo'] is False:
        create_historial(encargado.id, encargado.nombre, encargado.alias, proyecto.id, proyecto.nombre, cargo.id, cargo.nombre, ahora, ahora, None, data['sueldo_encargado'], None, data['tipo_sueldo'])
    else:
        create_historial(encargado.id, encargado.nombre, encargado.alias, proyecto.id, proyecto.nombre, cargo.id, cargo.nombre, proyecto.fecha_inicio, proyecto.fecha_fin, None, data['sueldo_encargado'], None, data['tipo_sueldo'])
    proyecto.actualizar_empleados()
    db.session.commit()
    current_app.logger.info(f'Proyecto con id {proyecto.id} creado.')
    return jsonify({'message':'Proyecto creado con exito', 'proyecto':proyecto.serialize()}), 201


@bp.route('/<int:id>', methods = ['PUT', 'PATCH'])
@token_required(user_type='admin')
def update_proyecto(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    alerta_actualizacion_segmentos = False

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    
    historiales = Historial.query.filter_by(proyecto_id=proyecto.id).all()
    data = request.get_json()

    if 'nombre' in data:
        proyecto.nombre = data['nombre']
        if historiales:
            for historial in historiales:
                historial.nombre_proyecto = data['nombre']

    if 'empleado_id' in data:
        empleado_id = data['empleado_id']
        nuevo_encargado = Empleado.query.get(empleado_id)
        if not nuevo_encargado:
            current_app.logger.warning(f'Nuevo encargado con id {empleado_id} no encontrado')
            return jsonify({'message':'Nuevo encargado no encontrado'}), 404
        
        cargo = Cargo.query.get(1)
        
        segmentos = proyecto.segmentos
        
        if segmentos:
            historiales_futuros_antiguo_encargado = Historial.query.filter_by(empleado_id=proyecto.empleado_id, proyecto_id=proyecto.id, cargo_id=1).filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None)).all()
            historiales_futuros_nuevo_encargado = Historial.query.filter_by(empleado_id=nuevo_encargado.id, proyecto_id=proyecto.id).filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None)).all()
            if historiales_futuros_antiguo_encargado:
                for historial in historiales_futuros_antiguo_encargado:
                    sueldo = historial.sueldo
                    tipo_sueldo = historial.tipo_sueldo
                    db.session.delete(historial)
            elif historiales_futuros_nuevo_encargado:
                for historial in historiales_futuros_nuevo_encargado:
                    db.session.delete(historial)
            else:
                current_app.logger.warning('No puedes cambiar de encargado si el proyecto ya no tiene segmentos futuros')
                return jsonify({'message':'No puedes cambiar de encargado si el proyecto ya no tiene segmentos futuros'}),400
            
            for segmento in segmentos:
                if segmento.fecha_inicio < ahora and segmento.fecha_fin >= ahora:
                    create_historial(nuevo_encargado.id, nuevo_encargado.nombre, nuevo_encargado.alias, proyecto.id, proyecto.nombre, cargo.id, cargo.nombre, ahora, segmento.fecha_fin, None, sueldo,segmento.id, tipo_sueldo)
                elif segmento.fecha_inicio < ahora and segmento.fecha_fin < ahora:
                    continue
                else: 
                     create_historial(nuevo_encargado.id, nuevo_encargado.nombre, nuevo_encargado.alias, proyecto.id, proyecto.nombre, cargo.id, cargo.nombre, segmento.fecha_inicio, segmento.fecha_fin, None, sueldo,segmento.id, tipo_sueldo)
        else:     
            if proyecto.fecha_inicio > ahora:
                historial_antiguo_encargado = Historial.query.filter_by(empleado_id=proyecto.empleado_id, proyecto_id=proyecto.id, cargo_id=1, segmento_id = None).first()
                db.session.delete(historial_antiguo_encargado)
                sueldo = historial_antiguo_encargado.sueldo
                tipo_sueldo = historial_antiguo_encargado.tipo_sueldo
                create_historial(nuevo_encargado.id, nuevo_encargado.nombre, nuevo_encargado.alias, proyecto.id, proyecto.nombre, cargo.id, cargo.nombre, proyecto.fecha_inicio, proyecto.fecha_fin, None, sueldo,None, tipo_sueldo)
            else:
                if proyecto.fecha_fin > ahora:  
                    historial_antiguo_encargado = Historial.query.filter_by(empleado_id=proyecto.empleado_id, proyecto_id=proyecto.id, cargo_id=1, segmento_id = None).first()
                    historial_antiguo_encargado.fecha_egreso = ahora
                    historial_nuevo_encargado = Historial.query.filter_by(empleado_id=nuevo_encargado.id, proyecto_id=proyecto.id, segmento_id = None).first()
                    if historial_nuevo_encargado:
                        historial_nuevo_encargado.fecha_egreso = ahora
                    sueldo = historial_antiguo_encargado.sueldo
                    tipo_sueldo = historial_antiguo_encargado.tipo_sueldo
                    create_historial(nuevo_encargado.id, nuevo_encargado.nombre, nuevo_encargado.alias, proyecto.id, proyecto.nombre, cargo.id, cargo.nombre, ahora, proyecto.fecha_fin, None, sueldo,None, tipo_sueldo)
                else:
                    current_app.logger.warning('No puedes cambiar de encargado si el proyecto ya termino')
                    return jsonify({'message':'No puedes cambiar de encargado si el proyecto ya termino'}),400
        
        proyecto.empleado_id = nuevo_encargado.id
        proyecto.nombre_encargado = nuevo_encargado.nombre
        nuevo_encargado.cargo_id = 1
        
        db.session.commit()
        
    
    if 'fecha_inicio' in data:
        fecha_inicio_str = data['fecha_inicio']   
        fecha_inicio = datetime.strptime(fecha_inicio_str, '%d-%m-%Y')
        fecha_inicio_mysql = fecha_inicio.strftime('%Y-%m-%d')
        proyecto.fecha_inicio = fecha_inicio_mysql
        alerta_actualizacion_segmentos = True 
        if historiales:
            for historial in historiales:
                if historial.segmento_id == None:
                    historial.fecha_ingreso = fecha_inicio_mysql
    
    if 'fecha_fin' in data:
        fecha_fin_str = data['fecha_fin']   
        fecha_fin = datetime.strptime(fecha_fin_str, '%d-%m-%Y')
        fecha_fin = fecha_fin.replace(hour=23, minute=59, second=59)
        fecha_fin_mysql = fecha_fin.strftime('%Y-%m-%d %H:%M:%S')
        proyecto.fecha_fin = fecha_fin_mysql
        alerta_actualizacion_segmentos = True
        if historiales:
            for historial in historiales:
                if historial.segmento_id == None:
                    historial.fecha_egreso = fecha_fin_mysql
    
    if 'locacion_id' in data:
        locacion = Locacion.query.get(data['locacion_id'])
        if not locacion:
            current_app.logger.warning(f'La locacion con id {locacion.id}')
            return jsonify({'message':'Esa locacion no existe'}),400
        else:
            proyecto.locacion_id = locacion.id
            proyecto.nombre_locacion = locacion.nombre
    
    if 'activo' in data:
        proyecto.activo = data['activo']
        if proyecto.activo is False:
            segmentos = proyecto.segmentos
            if segmentos:
                for segmento in segmentos:
                    historiales = Historial.query.filter_by(proyecto_id=proyecto.id, segmento_id=segmento.id).all()
                    if segmento.fecha_inicio < ahora and segmento.fecha_fin >= ahora:
                        for historial in historiales:
                            historial.fecha_egreso = ahora
                    elif segmento.fecha_inicio > ahora:
                        for historial in historiales:
                            db.session.delete(historial)
                    else:
                        continue
            historiales_futuros = Historial.query.filter_by(proyecto_id=proyecto.id).filter(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None)).all()
            if historiales_futuros:
                for historial in historiales_futuros:
                    historial.fecha_egreso = ahora
            
    
    proyecto.actualizar_empleados()
    db.session.commit()

    current_app.logger.info(f'Proyecto con id {proyecto.id} actualizado.')
    response = {
        'message': 'Proyecto actualizado con exito',
        'proyecto': proyecto.serialize()
    }
    if alerta_actualizacion_segmentos:
        response['alerta'] = 'Actualiza las fechas de los segmentos si es necesario'
    return jsonify(response)


@bp.route('/<int:id>/impactoEliminacion', methods=['GET'])
@token_required(user_type='admin')
def impacto_eliminacion_proyecto(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message': 'Proyecto no encontrado'}), 404

    empleados_distintos = (
        db.session.query(func.count(func.distinct(Historial.empleado_id)))
        .filter(Historial.proyecto_id == id)
        .scalar()
    ) or 0

    return jsonify({
        'proyecto_id': id,
        'nombre': proyecto.nombre,
        'registros_historial': Historial.query.filter_by(proyecto_id=id).count(),
        'empleados_distintos_historial': empleados_distintos,
        'segmentos': Segmento.query.filter_by(proyecto_id=id).count(),
        'asistencias': Asistencia.query.filter_by(proyecto_id=id).count(),
        'empleados_exentos': EmpleadoExento.query.filter_by(proyecto_id=id).count(),
    })


@bp.route('/<int:id>', methods = ['DELETE'])
@token_required(user_type='admin')
def delete_proyecto(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}),404
    Asistencia.query.filter_by(proyecto_id=id).delete(synchronize_session=False)
    EmpleadoExento.query.filter_by(proyecto_id=id).delete(synchronize_session=False)
    db.session.delete(proyecto)
    db.session.commit()

    current_app.logger.info(f'Proyecto con id {id} eliminado')
    return jsonify({'message':'Proyecto eliminado con exito'})


@bp.route('/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def get_proyecto(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}),404
    return jsonify(proyecto.serialize())


@bp.route('/getProyectosByIdEmpleado/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def get_proyectos_by_empleado(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado = Empleado.query.get(id)
    if empleado:
        empleado_serializado = empleado.serialize()
        # Extraer solo la información de proyectos asignados
        proyectos_asignados = empleado_serializado.get('proyectos_asignados', [])
        current_app.logger.info('Proyectos obtenidos.')
        return jsonify({'proyectos': proyectos_asignados})
    else:
        current_app.logger.warning(f'Empleado con id {id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}),404
    

@bp.route('/getProyectosActivos', methods = ['GET'])
@token_required(user_type='admin')
def get_proyecto_activo():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    ahora = ahora_mx()

    proyectos = Proyecto.query.filter_by(activo=True).all()
    empleados_activos = Empleado.query.filter_by(activo=True).count()

    Historial_Alias = aliased(Historial)
    cantidad_empleados_disponibles = db.session.query(func.count(func.distinct(Empleado.id))).outerjoin(
    Historial, Empleado.id == Historial.empleado_id
    ).filter(
        Empleado.activo == True,
        or_(
            # Empleados sin historiales
            Historial.id.is_(None),
            # Empleados donde todos los historiales tienen fecha de egreso anterior a la fecha actual
            ~db.session.query(Historial_Alias)
            .filter(
                and_(
                    Historial_Alias.empleado_id == Empleado.id,
                    Historial_Alias.fecha_egreso >= ahora
                )
            ).exists()
        )
    ).scalar()

    if len(proyectos) > 0 :
        serialized_proyectos = [proyecto.serialize(incluir_vacantes=False) for proyecto in proyectos]
        current_app.logger.info('Proyectos activos encontrados.')
        return jsonify({
            'proyectos_activos': serialized_proyectos,
            'empleados_activos': empleados_activos,
            'empleados_disponibles': cantidad_empleados_disponibles

        })
    else:
        current_app.logger.info('Ningun proyecto activo.')
        return jsonify({'message':'Ningún proyecto activo', 'empleados_activos': empleados_activos,
            'empleados_disponibles': cantidad_empleados_disponibles}), 201


@bp.route('/recalcularConteoEmpleados', methods=['POST'])
@token_required(user_type='admin')
def recalcular_conteo_empleados():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyectos = Proyecto.query.all()

    current_app.logger.info(f'Conteo de empleados recalculado para {len(proyectos)} proyectos.')
    return jsonify({
        'message': f'Conteo actualizado para {len(proyectos)} proyectos',
        'proyectos': [
            {'id': p.id, 'nombre': p.nombre, 'empleados': p.empleados}
            for p in proyectos
        ],
    })


@bp.route('/getAllProjects', methods = ['GET'])
@token_required(user_type='admin')
def get_all_proyectos():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    resultados = (
        db.session.query(
            Historial.proyecto_id,
            func.count(func.distinct(Historial.empleado_id)).label('total_empleados')
        )
        .outerjoin(Proyecto, Historial.proyecto_id == Proyecto.id)
        .group_by(Historial.proyecto_id)
        .all()
    )

    # Crear un diccionario para mapear proyecto_id a total_empleados
    total_empleados_dict = {proyecto_id: total_empleados for proyecto_id, total_empleados in resultados}

    # Consultar todos los proyectos
    proyectos = Proyecto.query.all()

    # Crear la lista de proyectos serializados con el total_empleados incluido
    proyectos_serializados = [
        {
            **proyecto.serialize(incluir_vacantes=False),  # Usa el método serialize del proyecto
            'total_empleados': total_empleados_dict.get(proyecto.id, 0)  # Agrega el total_empleados al resultado
        }
        for proyecto in proyectos
    ]
    
    return jsonify({'proyectos':proyectos_serializados})


@bp.route('/getProjectCost/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def get_project_cost(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}),404
    
    historial = Historial.query.filter_by(proyecto_id=id).all()
    costo_total = Decimal('0.0')

    for registro in historial:
        if registro.tipo_sueldo is not None and registro.sueldo is not None:
            f_inicio = registro.fecha_ingreso
            f_fin = registro.fecha_egreso if registro.fecha_egreso else datetime.now()

            delta = f_fin - f_inicio
            dias = delta.days + 1 #Para incluir el primer dia
            if dias <= 0:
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

            costo_total += (sueldo_diario * Decimal(str(dias)))
            
        else:
            current_app.logger.warning(f'No todos los registros tienen sueldo o tipo de sueldo')
            return jsonify({'message':'No todos los registros tienen sueldo o tipo de sueldo'}),404
        
    return {
            "costo_total": float(round(costo_total, 2)) 
            }


@bp.route('/<int:id>/cargosPlaneados', methods=['GET'])
@token_required(user_type='admin')
def get_cargos_planeados(id):
    current_app.logger.info(f'Acceso al endpoint: {request.url_rule.endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message': 'Proyecto no encontrado'}), 404

    fecha_str = request.args.get('fecha')          # dd-mm-yyyy, opcional
    if fecha_str:
        try:
            fecha = datetime.strptime(fecha_str, '%d-%m-%Y')
        except ValueError:
            return jsonify({'message': 'Formato de fecha inválido, se espera dd-mm-yyyy'}), 400
    else:
        ahora = ahora_mx()
        # Si el proyecto aún no arranca, la plantilla se evalúa a su fecha de inicio
        fecha = max(ahora, proyecto.fecha_inicio) if proyecto.fecha_inicio else ahora

    try:
        slots = (ProyectoCargoSlot.query
                 .filter_by(proyecto_id=id)
                 .order_by(ProyectoCargoSlot.cargo_id.asc())
                 .all())
        payload = [s.serialize(fecha) for s in slots]
    except Exception:
        current_app.logger.exception(f'Error en cargosPlaneados proyecto={id}')
        return jsonify({'message': 'Error interno'}), 500

    return jsonify({
        'proyecto_id': id,
        'fecha': fecha.strftime('%d-%m-%Y'),
        'cargos_planeados': payload,
    })


@bp.route('/<int:id>/cargosPlaneados', methods=['POST'])
@token_required(user_type='admin')
def create_cargo_planeado(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({'message': 'Proyecto no encontrado'}), 404

    data = request.get_json() or {}
    cargo_id = data.get('cargo_id')
    cantidad = data.get('cantidad')

    if cargo_id is None or cantidad is None:
        return jsonify({'message': 'Faltan cargo_id o cantidad'}), 400
    try:
        cantidad = int(cantidad)
    except (TypeError, ValueError):
        return jsonify({'message': 'CantidadInvalida'}), 400
    if cantidad < 1:
        return jsonify({'message': 'CantidadInvalida'}), 400

    cargo = Cargo.query.get(cargo_id)
    if not cargo:
        return jsonify({'message': 'CargoNoEncontrado'}), 404
    if cargo.id == 1:
        return jsonify({'message': 'No puedes planear el cargo Encargado de proyecto'}), 400

    # La plantilla es del proyecto completo: un solo renglón por cargo, sin turno.
    # El turno se elige después, al asignar a cada empleado.
    existente = ProyectoCargoSlot.query.filter_by(proyecto_id=id, cargo_id=cargo_id).first()
    if existente:
        return jsonify({'message': 'CargoYaPlaneado'}), 409

    slot = ProyectoCargoSlot(proyecto_id=id, cargo_id=cargo_id, cantidad=cantidad)
    db.session.add(slot)
    db.session.commit()

    current_app.logger.info(
        f'Slot de cargo planeado creado: proyecto={id}, cargo={cargo_id}, cantidad={cantidad}'
    )
    return jsonify({'message': 'Cargo planeado creado', 'cargo_planeado': slot.serialize()}), 201


@bp.route('/<int:id>/cargosPlaneados/<int:slot_id>', methods=['PUT', 'PATCH'])
@token_required(user_type='admin')
def update_cargo_planeado(id, slot_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    slot = ProyectoCargoSlot.query.get(slot_id)
    if not slot or slot.proyecto_id != id:
        return jsonify({'message': 'SlotNoEncontrado'}), 404

    data = request.get_json() or {}
    nueva_cantidad = slot.cantidad
    nuevo_cargo_id = slot.cargo_id

    if 'cantidad' in data:
        try:
            nueva_cantidad = int(data['cantidad'])
        except (TypeError, ValueError):
            return jsonify({'message': 'CantidadInvalida'}), 400

    if 'cargo_id' in data:
        try:
            nuevo_cargo_id = int(data['cargo_id'])
        except (TypeError, ValueError):
            return jsonify({'message': 'CargoInvalido'}), 400
        if not Cargo.query.get(nuevo_cargo_id):
            return jsonify({'message': 'CargoNoEncontrado'}), 404
        if nuevo_cargo_id == 1:
            return jsonify({'message': 'No puedes planear el cargo Encargado de proyecto'}), 400

    if nuevo_cargo_id != slot.cargo_id:
        duplicado = ProyectoCargoSlot.query.filter_by(
            proyecto_id=id, cargo_id=nuevo_cargo_id
        ).first()
        if duplicado and duplicado.id != slot.id:
            return jsonify({'message': 'CargoYaPlaneado'}), 409

    ahora = ahora_mx()
    llenos_actuales = slot.asignados_desde(ahora)

    # Mover el cargo de un slot ocupado dejaría a sus ocupantes sin plantilla a la que
    # pertenecer, así que primero hay que liberarlo.
    if llenos_actuales and nuevo_cargo_id != slot.cargo_id:
        return jsonify({
            'message': 'CupoOcupado',
            'detalle': f'No puedes cambiar el cargo: hay {llenos_actuales} '
                       f'plaza(s) ocupada(s) en este slot.',
        }), 409

    if nueva_cantidad < max(1, llenos_actuales):
        return jsonify({
            'message': 'CantidadInvalida',
            'detalle': f'No puedes bajar de {llenos_actuales} (plazas ya ocupadas).',
        }), 400

    slot.cantidad = nueva_cantidad
    slot.cargo_id = nuevo_cargo_id
    db.session.commit()

    current_app.logger.info(f'Slot {slot_id} del proyecto {id} actualizado.')
    return jsonify({'message': 'Cargo planeado actualizado', 'cargo_planeado': slot.serialize()})


@bp.route('/<int:id>/cargosPlaneados/<int:slot_id>', methods=['DELETE'])
@token_required(user_type='admin')
def delete_cargo_planeado(id, slot_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    slot = ProyectoCargoSlot.query.get(slot_id)
    if not slot or slot.proyecto_id != id:
        return jsonify({'message': 'SlotNoEncontrado'}), 404

    if slot.asignados_desde(ahora_mx()) > 0:
        return jsonify({'message': 'CupoOcupado'}), 409

    db.session.delete(slot)
    db.session.commit()
    current_app.logger.info(f'Slot {slot_id} del proyecto {id} eliminado.')
    return ('', 204)


@bp.route('/<int:id>/vacantes', methods=['GET'])
@token_required(user_type='admin')
def get_vacantes_proyecto(id):
    estado = request.args.get('estado', 'pendiente')
    query = VacanteProgramada.query.filter_by(proyecto_id=id)
    if estado != 'todas':
        query = query.filter_by(estado=estado)
    vacantes = query.order_by(VacanteProgramada.fecha_disponible.asc()).all()
    return jsonify({'vacantes': [v.serialize() for v in vacantes]})


@bp.route('/vacantesPendientes', methods=['GET'])
@token_required(user_type='admin')
def get_vacantes_pendientes():
    """Para el badge / lista global de recordatorios en la app."""
    vacantes = (VacanteProgramada.query
                .filter_by(estado='pendiente')
                .filter(VacanteProgramada.fecha_disponible >= ahora_mx())
                .order_by(VacanteProgramada.fecha_disponible.asc())
                .all())
    return jsonify({'total': len(vacantes), 'vacantes': [v.serialize() for v in vacantes]})


@bp.route('/vacantes/<int:vacante_id>/descartar', methods=['PATCH'])
@token_required(user_type='admin')
def descartar_vacante(vacante_id):
    vacante = VacanteProgramada.query.get(vacante_id)
    if not vacante:
        return jsonify({'message': 'Vacante no encontrada'}), 404
    if vacante.estado != 'pendiente':
        return jsonify({'message': 'La vacante ya fue cubierta o descartada'}), 400
    vacante.estado = 'descartada'
    db.session.commit()
    return jsonify({'message': 'Recordatorio descartado', 'vacante': vacante.serialize()})


@bp.route('/vacantes/<int:vacante_id>/cubrir', methods=['POST'])
@token_required(user_type='admin')
def cubrir_vacante(vacante_id):
    current_app.logger.info(f'Acceso al endpoint: {request.url_rule.endpoint}.')
    ahora = ahora_mx()

    vacante = VacanteProgramada.query.get(vacante_id)
    if not vacante:
        return jsonify({'message': 'Vacante no encontrada'}), 404
    if vacante.estado != 'pendiente':
        return jsonify({'message': 'La vacante ya fue cubierta o descartada'}), 400

    data = request.get_json() or {}
    if 'empleado_id' not in data:
        return jsonify({'message': 'Falta empleado_id'}), 400

    empleado = Empleado.query.filter_by(id=data['empleado_id'], activo=True).first()
    if not empleado:
        return jsonify({'message': 'El empleado no está activo o no existe'}), 400

    proyecto = Proyecto.query.get(vacante.proyecto_id)
    if not proyecto or not proyecto.activo:
        return jsonify({'message': 'Proyecto no encontrado o inactivo'}), 400

    # fecha_disponible ya trae la regla correcta según el caso:
    #   caso 2 (se fue a medio segmento/proyecto) -> el día siguiente a su egreso
    #   caso 3 (segmento cancelado)               -> el inicio de ese segmento
    # Si el hueco ya se abrió, la cobertura empieza hoy: nadie entra con fecha retroactiva,
    # y antedatarla la traslaparía con la plaza que el empleado viene dejando.
    fecha_ingreso = max(vacante.fecha_disponible, inicio_del_dia(ahora))

    # Aunque el cliente ve UNA vacante, por dentro se crea un Historial por segmento,
    # que es como el resto del sistema espera los datos (asistencia, costos, serialize).
    segmentos_ids = json.loads(vacante.segmentos_afectados) if vacante.segmentos_afectados else []
    tramos = []                                       # [(ingreso, egreso, segmento_id)]
    if segmentos_ids:
        segmentos = (Segmento.query
                     .filter(Segmento.id.in_(segmentos_ids))
                     .order_by(Segmento.fecha_inicio.asc()).all())
        for segmento in segmentos:
            ingreso = max(segmento.fecha_inicio, fecha_ingreso)   # el primero arranca a media
            if ingreso > segmento.fecha_fin:
                continue
            tramos.append((ingreso, segmento.fecha_fin, segmento.id))
    else:
        # El proyecto no maneja segmentos: un solo tramo hasta el fin del periodo.
        tramos.append((fecha_ingreso, vacante.fecha_fin_cobertura or proyecto.fecha_fin, None))

    if not tramos:
        return jsonify({'message': 'Ya no queda periodo por cubrir en esta vacante'}), 400

    cargo_id = data.get('cargo_id', vacante.cargo_id)
    sueldo = data.get('sueldo', vacante.sueldo_referencia)
    tipo_sueldo = data.get('tipo_sueldo', vacante.tipo_sueldo_referencia)
    mover = quiere_cambio(data.get('cambio', 0))
    try:
        turno = normalizar_turno(data.get('turno'), default=vacante.turno)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400

    if any(egreso is None for _, egreso, _ in tramos):
        fin_cobertura = None                              # cobertura abierta
    else:
        fin_cobertura = max(egreso for _, egreso, _ in tramos)

    vacantes_encadenadas = []
    try:
        if mover:
            # El reemplazo también viene de otro proyecto -> se repite la misma lógica
            # y se generan nuevas vacantes en cadena. Va antes de validar para que el
            # hueco que deja ya esté liberado.
            # Se corta justo el día en que entra aquí, no a la hora actual: así, a quien
            # se mueve el mismo día en que entró se le borra la plaza anterior en lugar
            # de dejarle un rango invertido.
            vacantes_encadenadas = programar_salidas_por_cambio(
                empleado, proyecto, fecha_ingreso, ahora,
                cargo_destino_id=cargo_id, turno_destino=turno)

        validar_asignacion_disponible(empleado, proyecto, cargo_id, turno,
                                      fecha_ingreso, fin_cobertura)

        nombre_cargo = Cargo.query.get(cargo_id).nombre
        historiales = [
            create_historial(empleado.id, empleado.nombre, empleado.alias,
                             proyecto.id, proyecto.nombre, cargo_id, nombre_cargo,
                             ingreso, egreso, None, sueldo, seg_id, tipo_sueldo,
                             commit=False, turno=turno)
            for ingreso, egreso, seg_id in tramos
        ]
        db.session.flush()

        vacante.estado = 'cubierta'
        vacante.empleado_entrante_id = empleado.id
        vacante.historial_cobertura_id = historiales[0].id

        proyecto.actualizar_empleados()
        for v in vacantes_encadenadas:
            afectado = Proyecto.query.get(v.proyecto_id)
            if afectado:
                afectado.actualizar_empleados()
        db.session.commit()
    except ValueError as e:
        db.session.rollback()
        current_app.logger.warning(f'Vacante {vacante_id} no se pudo cubrir: {e}')
        return jsonify({'message': str(e)}), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception(f'Error al cubrir la vacante {vacante_id}')
        return jsonify({'message': 'Error interno al cubrir la vacante'}), 500

    pendientes = [v.serialize() for v in vacantes_encadenadas if v.estado == 'pendiente']
    return jsonify({
        'message': f'{empleado.nombre} queda programado para ingresar el '
                   f'{fecha_ingreso.strftime("%d-%m-%Y")}',
        'vacante': vacante.serialize(),
        'historiales': [h.serialize() for h in historiales],   # uno por segmento cubierto
        'hay_vacantes_programadas': len(pendientes) > 0,
        'vacantes_programadas': pendientes,
    })