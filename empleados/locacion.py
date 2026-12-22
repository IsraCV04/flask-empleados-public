from flask import request, jsonify, Blueprint, current_app
from sqlalchemy import asc
from .models import Locacion,Proyecto
from empleados import db
from .usuarios import token_required

bp = Blueprint('locacion', __name__, url_prefix = '/locacion')

@bp.route('/crear', methods = ['POST'])
@token_required(user_type='admin')
def create_locacion():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    try:
        nombre = data['nombre']
        direccion = data['direccion']
        latitud = data['latitud']
        longitud = data['longitud']
    except KeyError as e:
        return {"error": f"Missing key: {str(e)}"}

    existing_locacion = Locacion.query.filter_by(nombre=nombre, direccion=direccion).first()
    if existing_locacion:
        current_app.logger.warning(f'Locacion con id {existing_locacion.id} ya existe.')
        return jsonify({"error": "La locación ya existe"}), 409  

    locacion = Locacion(nombre=nombre, direccion=direccion, latitud=latitud, longitud=longitud)
    db.session.add(locacion)
    db.session.commit()
    current_app.logger.info(f'Locacion con id {locacion.id} creada.')
    return jsonify({'message':'Locacion creada con exito', 'locacion':locacion.serialize()}), 201 


@bp.route('/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def obtener_locacion(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    locacion = Locacion.query.get(id)
    if not locacion:
        current_app.logger.warning(f'Locacion con id {id} no encontrada.')
        return jsonify({'message':'Locacion no encontrada'}), 404
    
    current_app.logger.info(f'Locacion con id {id} encontrada.')
    return jsonify(locacion.serialize())


@bp.route('/<int:id>', methods = ['PUT', 'PATCH'])
@token_required(user_type='admin')
def editar_locacion(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    locacion = Locacion.query.get(id)
    if not locacion:
        current_app.logger.warning(f'Locacion con id {id} no encontrada.')
        return jsonify({'message':'Locacion no encontrada'}), 404
    
    proyectos = Proyecto.query.filter_by(locacion_id=locacion.id)
    data = request.get_json()
    if 'nombre' in data:
        locacion.nombre = data['nombre']
        if proyectos:
            for proyecto in proyectos:
                proyecto.nombre_locacion = data['nombre']
    if 'direccion' in data:
        locacion.direccion = data['direccion']
    if 'latitud' in data:
        locacion.latitud = data['latitud']
    if 'longitud' in data:
        locacion.longitud = data['longitud']
    db.session.commit()

    current_app.logger.info(f'Locacion con id {id} editada con exito.')
    return jsonify({'message':'Locacion actualizada con exito', 'locacion':locacion.serialize()})


@bp.route('/<int:id>', methods = ['DELETE'])
@token_required(user_type='admin')
def eliminar_locacion(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    locacion = Locacion.query.get(id)
    if not locacion:
        current_app.logger.warning(f'Locacion con id {id} no encontrada.')
        return jsonify({'message':'Locacion no encontrada'}), 404
    
    db.session.delete(locacion)
    db.session.commit()
    current_app.logger.info(f'Locacion con id {id} eliminada con exito.')
    return jsonify({'message':'Locacion eliminada con exito'})


@bp.route('/getAllLocations', methods = ['GET'])
@token_required(user_type='admin')
def get_all_locaciones():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    locaciones = Locacion.query.order_by(asc(Locacion.nombre)).all()
    if not locaciones:
        current_app.logger.warning('Ninguna locacion encontrada.')
        return jsonify({'message':'Ninguna locacion encontrado'}), 400
    else:
        locaciones_serializados = [locacion.serialize() for locacion in locaciones]
        current_app.logger.info(f'Locaciones encontradas.')
        return jsonify({'locaciones':locaciones_serializados})