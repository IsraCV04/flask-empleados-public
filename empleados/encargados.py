import jwt

from sqlalchemy import func
from functools import wraps
from flask import Blueprint, request, jsonify, current_app
from werkzeug.security import generate_password_hash
from .models import Usuario, Proyecto, Empleado, Historial, normalizar_turno
from empleados import db

bp = Blueprint('encargados', __name__, url_prefix='/encargados')


def token_required_encargado(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get('Authorization')

        if not auth_header:
            return jsonify({'message': 'Token es necesario!'}), 403

        try:
            token = auth_header.split(" ")[1]
            decoded = jwt.decode(
                token,
                current_app.config['JWT_SECRET_KEY_ENCARGADOS'],
                algorithms=["HS256"]
            )
            # Verificar que el tipo en el token sea realmente encargado
            if decoded.get('tipo') != 'encargado':
                return jsonify({'message': 'Acceso no autorizado para este rol'}), 403

            # Pasar el payload al endpoint a través de kwargs
            kwargs['encargado_token'] = decoded

        except jwt.ExpiredSignatureError:
            return jsonify({'message': 'Token ha expirado!'}), 403
        except jwt.InvalidTokenError:
            return jsonify({'message': 'Token inválido!'}), 403

        return f(*args, **kwargs)
    return decorated


@bp.route('/perfil', methods=['PATCH', 'PUT'])
@token_required_encargado
def update_perfil(**kwargs):
    encargado_token = kwargs['encargado_token']
    user = Usuario.query.get(encargado_token['id'])

    if not user:
        return jsonify({'message': 'Usuario no encontrado'}), 404

    data = request.get_json()

    if 'name' in data:
        user.name = data['name']
    if 'telefono' in data:
        user.telefono = data['telefono']
    if 'password' in data:
        user.password = generate_password_hash(data['password'])

    # Campos bloqueados: email, tipo, autorizado, activo
    campos_bloqueados = [k for k in data if k in ('email', 'tipo', 'autorizado', 'activo')]
    if campos_bloqueados:
        current_app.logger.warning(
            f'Encargado {user.email} intentó modificar campos restringidos: {campos_bloqueados}'
        )
        return jsonify({'message': f'No puedes modificar: {", ".join(campos_bloqueados)}'}), 403

    db.session.commit()
    current_app.logger.info(f'Perfil de encargado {user.email} actualizado.')
    return jsonify({'message': 'Perfil actualizado con éxito'}), 200


@bp.route('/proyectos/actuales', methods=['GET'])
@token_required_encargado
def proyectos_actuales(**kwargs):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado_id = kwargs['encargado_token']['id']

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        return jsonify({'message': 'Empleado no encontrado'}), 404

    proyectos = Proyecto.query.filter(
        func.lower(Proyecto.nombre_encargado) == func.lower(empleado.nombre),
        Proyecto.activo == True
    ).all()

    for proyecto in proyectos:
        proyecto.actualizar_empleados()
    db.session.commit()

    if len(proyectos) > 0 :
        serialized_proyectos = [proyecto.serialize() for proyecto in proyectos]
        current_app.logger.info('Proyectos activos encontrados.')
        return jsonify({
            'proyectos_activos': serialized_proyectos

        })
    else:
        current_app.logger.info('Ningun proyecto activo.')
        return jsonify({'message':'Ningún proyecto activo'}), 400


@bp.route('/proyectos/historico', methods=['GET'])
@token_required_encargado
def proyectos_historico(**kwargs):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    empleado_id = kwargs['encargado_token']['id']

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        return jsonify({'message': 'Empleado no encontrado'}), 404

    proyectos = Proyecto.query.filter(
        func.lower(Proyecto.nombre_encargado) == func.lower(empleado.nombre),
        Proyecto.activo == False
    ).all()

    for proyecto in proyectos:
        proyecto.actualizar_empleados()
    db.session.commit()

    if len(proyectos) > 0 :
        serialized_proyectos = [proyecto.serialize() for proyecto in proyectos]
        current_app.logger.info('Proyectos activos encontrados.')
        return jsonify({
            'proyectos_activos': serialized_proyectos

        })
    else:
        current_app.logger.info('Ningun proyecto activo.')
        return jsonify({'message':'Ningún proyecto activo'}), 400


@bp.route('/setCalification', methods=['POST'])
@token_required_encargado
def set_calification(**kwargs):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    empleado_id = data.get('empleado_id')
    proyecto_id = data.get('proyecto_id')
    calificacion = data.get('calificacion')
    # Opcionales: acotan la calificación a una sola plaza cuando el empleado tiene
    # varias asignaciones en el proyecto (otro cargo u otro turno).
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


@bp.route('/getProyecto/<int:id>', methods = ['GET'])
@token_required_encargado
def get_proyecto(id, **kwargs):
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