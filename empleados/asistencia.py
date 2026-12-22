from flask import request, jsonify, Blueprint, current_app
from .models import Empleado, Proyecto, Asistencia, Historial, EmpleadoExento, Locacion, Cargo
from sqlalchemy import or_,extract, and_,func
from .usuarios import token_required
import jwt
from empleados import db
from .tiempo import ahora_mx

bp =Blueprint('asistencia', __name__, url_prefix = '/asistencia')


@bp.route('/crear', methods = ['POST'])
@token_required(user_type='empleado')
def create_asistencia():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    # Obtener el token del encabezado de autorización
    auth_header = request.headers.get('Authorization')
    token = auth_header.split(" ")[1]
    
    # Decodificar el token para obtener el id del empleado
    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_EMPLEADOS'], algorithms=["HS256"])
    empleado_id = decoded['id']

    data = request.get_json()

    proyecto_id = data['proyecto_id']
    dispositivo_id = data['dispositivo_id']
    latitud = data['latitud']
    longitud = data['longitud']
    fecha = ahora_mx()
    

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    if proyecto.activo is False:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no esta activo')
        return jsonify({'message':'Proyecto no activo'}), 404

    historiales = Historial.query.filter_by(proyecto_id=proyecto.id, empleado_id=empleado.id).all()
    if not historiales:
        current_app.logger.warning(f'Empleado con id {empleado_id} no esta en proyecto con id {proyecto_id}')
        return jsonify({'message':'Ese empleado no esta en ese proyecto'}), 404
    
    fecha_inicio = proyecto.fecha_inicio
    if fecha < fecha_inicio:
        current_app.logger.warning(f'Fecha {fecha} menor a la fecha de inicio del proyecto {proyecto.fecha_inicio}')
        return jsonify({'message':'Fecha menor a la fecha inicio del proyecto'}), 404

    asistencias = Asistencia.query.all()
    for asistencia in asistencias:
        if asistencia.fecha.day == fecha.day and asistencia.fecha.month==fecha.month and asistencia.fecha.year==fecha.year and asistencia.dispositivo_id == dispositivo_id and asistencia.proyecto_id == proyecto_id:
            current_app.logger.warning(f'Asistencia con proyecto_id {proyecto_id}, año {fecha.year}, mes{fecha.month}, dia {fecha.day} y dispositivo_id {dispositivo_id} ya tomada')
            return jsonify({'message':'Dispositivo ya registrado'}), 404

    asistencia = Asistencia(empleado_id = empleado.id,
                            proyecto_id = proyecto.id,
                            fecha = fecha,
                            presente = data['presente'],
                            latitud = latitud,
                            longitud = longitud,
                            dispositivo_id = dispositivo_id
                            )
    db.session.add(asistencia)
    db.session.commit()
    
    current_app.logger.info(f'Asistencia con id {asistencia.id} creado.')
    return jsonify({'message':'Asistencia creada con exito', 'asistencia':asistencia.serialize()}), 201


@bp.route('/crearTablet', methods = ['POST'])
@token_required(user_type='empleado')
def create_asistencia_tablet():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    # Obtener el token del encabezado de autorización
    auth_header = request.headers.get('Authorization')
    token = auth_header.split(" ")[1]
    
    # Decodificar el token para obtener el id del empleado
    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_EMPLEADOS'], algorithms=["HS256"])
    empleado_id = decoded['id']

    data = request.get_json()

    proyecto_id = data['proyecto_id']
    dispositivo_id = data['dispositivo_id']
    latitud = data['latitud']
    longitud = data['longitud']
    fecha = ahora_mx()
    

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    if proyecto.activo is False:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no esta activo')
        return jsonify({'message':'Proyecto no activo'}), 404

    historiales = Historial.query.filter_by(proyecto_id=proyecto.id, empleado_id=empleado.id).all()
    if not historiales:
        current_app.logger.warning(f'Empleado con id {empleado_id} no esta en proyecto con id {proyecto_id}')
        return jsonify({'message':'Ese empleado no esta en ese proyecto'}), 404
    
    fecha_inicio = proyecto.fecha_inicio
    if fecha < fecha_inicio:
        current_app.logger.warning(f'Fecha {fecha} menor a la fecha de inicio del proyecto {proyecto.fecha_inicio}')
        return jsonify({'message':'Fecha menor a la fecha inicio del proyecto'}), 404

    empleado_exento = EmpleadoExento.query.filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id).first()
    if not empleado_exento: 
        current_app.logger.warning(f'Empleado con id {empleado.id} no esta exento en proyecto {proyecto.id}')
        return jsonify({'message':'Empleado no exento en ese proyecto'}), 400

    asistencia = Asistencia(empleado_id = empleado.id,
                            proyecto_id = proyecto.id,
                            fecha = fecha,
                            presente = data['presente'],
                            latitud = latitud,
                            longitud = longitud,
                            dispositivo_id = dispositivo_id
                            )
    db.session.add(asistencia)
    db.session.commit()
    
    current_app.logger.info(f'Asistencia con id {asistencia.id} creado.')
    return jsonify({'message':'Asistencia creada con exito', 'asistencia':asistencia.serialize()}), 201


@bp.route('/creardebug/<int:empleado_id>', methods = ['POST'])
def create_asistencia_debug(empleado_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()

    proyecto_id = data['proyecto_id']
    dispositivo_id = data['dispositivo_id']
    latitud = data['latitud']
    longitud = data['longitud']
    fecha = ahora_mx()
    

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    if proyecto.activo is False:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no esta activo')
        return jsonify({'message':'Proyecto no activo'}), 404

    historiales = Historial.query.filter_by(proyecto_id=proyecto.id, empleado_id=empleado.id).all()
    if not historiales:
        current_app.logger.warning(f'Empleado con id {empleado_id} no esta en proyecto con id {proyecto_id}')
        return jsonify({'message':'Ese empleado no esta en ese proyecto'}), 404
    
    if fecha < proyecto.fecha_inicio:
        current_app.logger.warning(f'Fecha {fecha} menor a la fecha de inicio del proyecto {proyecto.fecha_inicio}')
        return jsonify({'message':'Fecha menor a la fecha inicio del proyecto'}), 404

    asistencias = Asistencia.query.all()
    for asistencia in asistencias:
        if asistencia.fecha.day == fecha.day and asistencia.fecha.month==fecha.month and asistencia.fecha.year==fecha.year and asistencia.dispositivo_id == dispositivo_id and asistencia.proyecto_id == proyecto_id:
            current_app.logger.warning(f'Asistencia con proyecto_id {proyecto_id}, año {fecha.year}, mes{fecha.month}, dia {fecha.day} y dispositivo_id {dispositivo_id} ya tomada')
            return jsonify({'message':'Dispositivo ya registrado'}), 404

    asistencia = Asistencia(empleado_id = empleado.id,
                            proyecto_id = proyecto.id,
                            fecha = fecha,
                            presente = data['presente'],
                            latitud = latitud,
                            longitud = longitud,
                            dispositivo_id = dispositivo_id
                            )
    db.session.add(asistencia)
    db.session.commit()
    
    current_app.logger.info(f'Asistencia con id {asistencia.id} creado.')
    return jsonify({'message':'Asistencia creada con exito', 'asistencia':asistencia.serialize()}), 201


@bp.route('/getAsistenciasByEmpleadoId/<int:empleado_id>', methods = ['GET'])
@token_required(user_type='admin')
def getAsistenciasByEmpleadoId(empleado_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    asistencias = empleado.asistencias
    if asistencias:
        serialized_asistencias = []
        for asistencia in asistencias:
            serialized_asistencias.append(asistencia.serialize())
        return jsonify({'asistencias':serialized_asistencias})
    else:
        current_app.logger.warning(f'Empleado con id {empleado_id} no tiene asistencias')
        return jsonify({'message':'Empleado sin asistencias'}), 400
    

@bp.route('/getAsistenciasByProyectoId/<int:proyecto_id>', methods = ['GET'])
@token_required(user_type='admin')
def getAsistenciasByProyectoId(proyecto_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    
    asistencias_por_empleado = (
        db.session.query(
            Empleado.id,
            Empleado.nombre,
            func.count(Asistencia.id).label('cantidad_asistencias')
        )
        .join(Asistencia, Empleado.id == Asistencia.empleado_id)
        .filter(Asistencia.proyecto_id == proyecto_id)
        .group_by(Empleado.id)
        .all()
    )

    if not asistencias_por_empleado:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no tiene asistencias')
        return jsonify({'message':'Proyecto sin asistencias'}), 400

    # Convertir los resultados en el formato JSON solicitado
    resultado = [
        {'empleado_id':id, 'nombre_empleado': nombre, 'cantidad_asistencias': cantidad}
        for id,nombre, cantidad in asistencias_por_empleado
    ]
    current_app.logger.warning('Asistencias encontradas')
    return jsonify({'asistencias':resultado})      
    

@bp.route('/getAsistenciasByProyectoIdAndEmpleadoId', methods = ['POST'])
@token_required(user_type='admin')
def getAsistenciasByProyectoIdAndEmpleadoId():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()

    proyecto_id = data['proyecto_id']
    empleado_id = data['empleado_id']

    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({'message':'Proyecto no encontrado'}), 404
    
    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'message':'Empleado no encontrado'}), 404
    
    historiales = Historial.query.filter_by(proyecto_id=proyecto.id, empleado_id=empleado.id).all()
    if not historiales:
        current_app.logger.warning(f'Empleado con id {empleado_id} no esta en proyecto con id {proyecto_id}')
        return jsonify({'message':'Ese empleado no esta en ese proyecto'}), 404
    
    asistencias_proyecto = proyecto.asistencias
    asistencias_empleado = []
    if asistencias_proyecto:
        for asistencia in asistencias_proyecto:
            if asistencia.empleado_id == empleado.id:
                asistencias_empleado.append(asistencia)
        serialized_asistencias = [asistencia.serialize() for asistencia in asistencias_empleado]
        current_app.logger.warning('Asistencias encontradas')
        return jsonify({'asistencias':serialized_asistencias})
    else:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no tiene asistencias')
        return jsonify({'message':'Proyecto sin asistencias'}), 400


@bp.route('/<int:asistencia_id>', methods = ['GET'])
@token_required(user_type='admin')
def getAsistencia(asistencia_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    asistencia = Asistencia.query.get(asistencia_id)
    if not asistencia:
        current_app.logger.warning(f'Asistencia con id {asistencia_id} no encontrada')
        return jsonify({'message':'Asistencia no encontrada'}), 404
    
    current_app.logger.info(f'Asistencia con id {asistencia_id} obtenido.')
    return jsonify(asistencia.serialize())


@bp.route('/<int:asistencia_id>', methods=['DELETE'])
@token_required(user_type='admin')
def delete_asistencia(asistencia_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    asistencia = Asistencia.query.get(asistencia_id)
    if not asistencia:
        current_app.logger.warning(f'Asistencia con id {asistencia_id} no encontrado')
        return jsonify({'message':'Asistencia no encontrada'}), 404
    else:
        db.session.delete(asistencia)
        db.session.commit()
        current_app.logger.info(f'Asistencia con id {asistencia_id} eliminada con exito')
        return jsonify({'message':'Asistencia eliminada con exito'})


@bp.route('/getProjectsToCheck', methods=['GET'])
@token_required(user_type='empleado')
def getProjectsToCheck():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    # Obtener el token del encabezado de autorización
    auth_header = request.headers.get('Authorization')
    token = auth_header.split(" ")[1]
    
    # Decodificar el token para obtener el id del empleado
    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_EMPLEADOS'], algorithms=["HS256"])
    empleado_id = decoded['id']

    ahora = ahora_mx()

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'error':'Empleado no encontrado'}), 400

    historiales_futuros = Historial.query.filter_by(empleado_id=empleado.id).filter(and_(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None), Historial.fecha_ingreso<=ahora)).all()
    if not historiales_futuros:
        current_app.logger.warning(f'Empleado con id {empleado_id} sin proyectos que asistir')
        return jsonify({'error':'Empleado sin proyectos que asistir'}), 400

    proyectos_to_check = []
    for historial in historiales_futuros:
        asistencia_tomada = False
        proyecto = Proyecto.query.get(historial.proyecto_id)
        if proyecto:
            asistencia = Asistencia.query.filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id) \
                .filter(extract('day', Asistencia.fecha) == ahora.day) \
                .filter(extract('month', Asistencia.fecha) == ahora.month) \
                .filter(extract('year', Asistencia.fecha) == ahora.year) \
                .first()
            if asistencia:
                asistencia_tomada = True
              
            cargo = Cargo.query.get(historial.cargo_id)
            locacion = Locacion.query.get(proyecto.locacion_id)

            proyectos_to_check.append({
                'proyecto_id':proyecto.id,
                'nombre':proyecto.nombre,
                'fecha_inicio': proyecto.fecha_inicio.strftime('%d-%m-%Y') if proyecto.fecha_inicio else None,
                'fecha_fin': proyecto.fecha_fin.strftime('%d-%m-%Y') if proyecto.fecha_fin else None,
                'asistencia_tomada':asistencia_tomada,
                'latitud':locacion.latitud,
                'longitud':locacion.longitud,
                'cargo':cargo.nombre
            })

    current_app.logger.info('Proyectos obtenidos.')
    return jsonify({'proyectos': proyectos_to_check}),200


@bp.route('/getProjectsToCheckdebug/<int:empleado_id>', methods=['GET'])
def getProjectsToCheckdebug(empleado_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({'error':'Empleado no encontrado'}), 400

    historiales_futuros = Historial.query.filter_by(empleado_id=empleado.id).filter(and_(or_(Historial.fecha_egreso >= ahora, Historial.fecha_egreso == None), Historial.fecha_ingreso<=ahora)).all()
    if not historiales_futuros:
        current_app.logger.warning(f'Empleado con id {empleado_id} sin proyectos que asistir')
        return jsonify({'error':'Empleado sin proyectos que asistir'}), 400

    proyectos_to_check = []
    for historial in historiales_futuros:
        asistencia_tomada = False
        proyecto = Proyecto.query.get(historial.proyecto_id)
        if proyecto:
            asistencia = Asistencia.query.filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id) \
                .filter(extract('day', Asistencia.fecha) == ahora.day) \
                .filter(extract('month', Asistencia.fecha) == ahora.month) \
                .filter(extract('year', Asistencia.fecha) == ahora.year) \
                .first()
            if asistencia:
                asistencia_tomada = True
              
            cargo = Cargo.query.get(historial.cargo_id)
            locacion = Locacion.query.get(proyecto.locacion_id)

            proyectos_to_check.append({
                'proyecto_id':proyecto.id,
                'nombre':proyecto.nombre,
                'fecha_inicio': proyecto.fecha_inicio.strftime('%d-%m-%Y') if proyecto.fecha_inicio else None,
                'fecha_fin': proyecto.fecha_fin.strftime('%d-%m-%Y') if proyecto.fecha_fin else None,
                'asistencia_tomada':asistencia_tomada,
                'latitud':locacion.latitud,
                'longitud':locacion.longitud,
                'cargo':cargo.nombre
            })

    current_app.logger.info('Proyectos obtenidos.')
    return jsonify({'proyectos': proyectos_to_check}),200