from flask import request, jsonify, Blueprint, current_app
from .models import Proyecto, Segmento, Historial, Empleado, Cargo
from datetime import datetime
from empleados import db
from .usuarios import token_required

bp = Blueprint('segmento', __name__, url_prefix = '/segmento')

@bp.route('/crear', methods=['POST'])
@token_required(user_type='admin')
def agregar_segmento():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    proyecto_id = data['proyecto_id']
    proyecto = Proyecto.query.get(proyecto_id)
    current_app.logger.info(f'Buscando proyecto con id {proyecto_id}.')

    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado.')
        return jsonify({"error": "Proyecto no encontrado"}), 400

    fecha_inicio_general =proyecto.fecha_inicio
    fecha_fin_general = proyecto.fecha_fin

    fecha_inicio_segmento_str = data['fecha_inicio']   
    fecha_inicio_segmento = datetime.strptime(fecha_inicio_segmento_str, '%d-%m-%Y')
    fecha_inicio_segmento_mysql = fecha_inicio_segmento.strftime('%Y-%m-%d')
    
    fecha_fin_segmento_str = data['fecha_fin']   
    fecha_fin_segmento = datetime.strptime(fecha_fin_segmento_str, '%d-%m-%Y')
    fecha_fin_segmento = fecha_fin_segmento.replace(hour=23, minute=59, second=59)
    fecha_fin_segmento_mysql = fecha_fin_segmento.strftime('%Y-%m-%d %H:%M:%S')

    if fecha_inicio_segmento_mysql > fecha_fin_segmento_mysql:
        current_app.logger.warning(f'fecha de inicio {fecha_inicio_segmento_mysql} no debe ser mayor a fecha de fin {fecha_fin_segmento_mysql}.')
        return jsonify({"error":"La fecha de inicio no debe ser mayor a la de fin"}), 404
    
    current_app.logger.info(f'Verificando que las fechas del segmento esten dentro de las del proyecto.')
    if (fecha_inicio_general <= fecha_inicio_segmento <= fecha_fin_general) and (fecha_inicio_general <= fecha_fin_segmento <= fecha_fin_general):
        nuevo_segmento = Segmento(
            proyecto_id=proyecto.id,
            fecha_inicio=fecha_inicio_segmento_mysql,
            fecha_fin=fecha_fin_segmento_mysql
        )
        db.session.add(nuevo_segmento)
        db.session.commit()

        historial_encargado = Historial.query.filter_by(proyecto_id=proyecto.id,empleado_id=proyecto.empleado_id, cargo_id=1).first()
        encargado = Empleado.query.get(historial_encargado.empleado_id)
        nuevo_historial_encargado = Historial(
                                        empleado_id = encargado.id,
                                        nombre_empleado = encargado.nombre,
                                        proyecto_id = proyecto.id,
                                        nombre_proyecto = proyecto.nombre,
                                        cargo_id = 1,
                                        segmento_id = nuevo_segmento.id,
                                        nombre_cargo = Cargo.query.get(1).nombre,
                                        fecha_ingreso = nuevo_segmento.fecha_inicio,
                                        fecha_egreso = nuevo_segmento.fecha_fin,
                                        calificacion = None,
                                        sueldo = historial_encargado.sueldo,
                                        tipo_sueldo = historial_encargado.tipo_sueldo
                                    )
        if historial_encargado.segmento_id is None:
            db.session.delete(historial_encargado)
        db.session.add(nuevo_historial_encargado)
        db.session.commit()

        current_app.logger.info(f'Segmento con id {nuevo_segmento.id} creado.')
        return jsonify(nuevo_segmento.serialize()), 201
    else:
        current_app.logger.warning(f'Las fechas {fecha_inicio_segmento_mysql} y {fecha_fin_segmento_mysql} no esta dentro del periodo del proyecto')
        return jsonify({"error": "Las fechas no estan dentro del periodo de tiempo del proyecto"}), 404
    

@bp.route('/<int:id>', methods=['PUT','PATCH'])
@token_required(user_type='admin')
def editar_segmento(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    segmento = Segmento.query.get(id)
    historiales = Historial.query.filter_by(segmento_id=segmento.id).all()
    
    data = request.get_json()
    
    if not segmento:
        current_app.logger.warning(f'Segmento con id {id} no encontrado')
        return jsonify({"error": "Segmento no encontrado"}), 400
    
    if 'proyecto_id' in data:
        proyecto = Proyecto.query.get(data['proyecto_id'])
        if not proyecto:
            return jsonify({"error": "Proyecto no encontrado"}), 400
        segmento.proyecto_id = proyecto.id
    if 'fecha_inicio' in data:
        fecha_inicio_segmento_str = data['fecha_inicio']   
        fecha_inicio_segmento = datetime.strptime(fecha_inicio_segmento_str, '%d-%m-%Y')
        fecha_inicio_segmento_mysql = fecha_inicio_segmento.strftime('%Y-%m-%d')
        segmento.fecha_inicio = fecha_inicio_segmento_mysql
        if historiales:
            for historial in historiales:
                historial.fecha_ingreso = fecha_inicio_segmento_mysql
    if 'fecha_fin' in data:
        fecha_fin_segmento_str = data['fecha_fin']   
        fecha_fin_segmento = datetime.strptime(fecha_fin_segmento_str, '%d-%m-%Y')
        fecha_fin_segmento = fecha_fin_segmento.replace(hour=23, minute=59, second=59)
        fecha_fin_segmento_mysql = fecha_fin_segmento.strftime('%Y-%m-%d %H:%M:%S')
        segmento.fecha_fin = fecha_fin_segmento_mysql
        if historiales:
            for historial in historiales:
                historial.fecha_egreso = fecha_fin_segmento_mysql

    db.session.commit()

    current_app.logger.info(f'Segmento con id {id} editado.')
    return jsonify({'message':'Segmento actualizado con exito', 'segmento':segmento.serialize()})


@bp.route('/<int:id>', methods=['DELETE'])
@token_required(user_type='admin')
def delete_segmento(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    segmento = Segmento.query.get(id)
    if not segmento:
        current_app.logger.warning(f'Segmento con id {id} no encontrado')
        return jsonify({"error": "Segmento no encontrado"}), 400
    db.session.delete(segmento)
    db.session.commit()

    current_app.logger.info(f'Segmento con id {id} eliminado.')
    return jsonify({'message':'Segmento eliminado con exito'})


@bp.route('/agregarSegmento/<int:proyecto_id>', methods=['POST'])
@token_required(user_type='admin')
def agregar_segmento_a_proyecto(proyecto_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {id} no encontrado')
        return jsonify({"error": "Proyecto no encontrado"}), 400
    
    data = request.get_json()
    empleado_ids = data.get('empleado_ids', [])

    fecha_inicio_general =proyecto.fecha_inicio
    fecha_fin_general = proyecto.fecha_fin

    fecha_inicio_segmento_str = data['fecha_inicio']   
    fecha_inicio_segmento = datetime.strptime(fecha_inicio_segmento_str, '%d-%m-%Y')
    fecha_inicio_segmento_mysql = fecha_inicio_segmento.strftime('%Y-%m-%d')
    
    fecha_fin_segmento_str = data['fecha_fin']   
    fecha_fin_segmento = datetime.strptime(fecha_fin_segmento_str, '%d-%m-%Y')
    fecha_fin_segmento_mysql = fecha_fin_segmento.strftime('%Y-%m-%d')

    if fecha_inicio_segmento_mysql > fecha_fin_segmento_mysql:
        current_app.logger.warning(f'fecha de inicio {fecha_inicio_segmento_mysql} no debe ser mayor a fecha de fin {fecha_fin_segmento_mysql}.')
        return jsonify({"error":"La fecha de inicio no debe ser mayor a la de fin"}), 404
    
    current_app.logger.info(f'Verificando que las fechas del segmento esten dentro de las del proyecto.')
    if (fecha_inicio_general <= fecha_inicio_segmento <= fecha_fin_general) and (fecha_inicio_general <= fecha_fin_segmento <= fecha_fin_general):
        nuevo_segmento = Segmento(
            proyecto_id=proyecto.id,
            fecha_inicio=fecha_inicio_segmento_mysql,
            fecha_fin=fecha_fin_segmento_mysql
        )
        db.session.add(nuevo_segmento)
        db.session.commit()

        # Asignar empleados al nuevo segmento
        for empleado_id in empleado_ids:
            empleado = Empleado.query.get(empleado_id)
            if empleado and empleado.activo is True:
                historial_anterior = Historial.query.filter_by(
                    empleado_id=empleado_id,
                    proyecto_id=proyecto_id
                ).first()
                historial = Historial(
                    empleado_id=empleado.id,
                    nombre_empleado=empleado.nombre,
                    proyecto_id=proyecto.id,
                    nombre_proyecto=proyecto.nombre,
                    cargo_id=historial_anterior.cargo_id,
                    nombre_cargo=historial_anterior.nombre_cargo,
                    fecha_ingreso=fecha_inicio_segmento_mysql, 
                    fecha_egreso=fecha_fin_segmento_mysql,
                    sueldo=historial_anterior.sueldo,
                    calificacion=None,
                    segmento_id=nuevo_segmento.id,
                    tipo_sueldo=historial_anterior.tipo_sueldo
                )
                db.session.add(historial)
            else:
                continue
        db.session.commit()
        current_app.logger.info(f'Segmento con id {nuevo_segmento.id} creado.')
        return jsonify(nuevo_segmento.serialize()), 201
    else:
        current_app.logger.warning(f'Las fechas {fecha_inicio_segmento_mysql} y {fecha_fin_segmento_mysql} no esta dentro del periodo del proyecto')
        return jsonify({"error": "Las fechas no estan dentro del periodo de tiempo del proyecto"}), 404