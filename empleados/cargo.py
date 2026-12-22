from flask import request, jsonify, Blueprint, current_app
from sqlalchemy import asc
from .models import Cargo, Historial
from empleados import db
from .usuarios import token_required

bp = Blueprint('cargo', __name__, url_prefix = '/cargo')

@bp.route('/crear', methods = ['POST'])
@token_required(user_type='admin')
def create_cargo():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    try:
        nombre = data['nombre']
    except KeyError as e:
        return {"error": f"Missing key: {str(e)}"}

    existing_cargo = Cargo.query.filter_by(nombre=nombre).first()
    if existing_cargo:
        current_app.logger.warning(f'El cargo con nombre {nombre} ya existe.')
        return jsonify({"error": "El cargo ya existe"}), 409  

    cargo = Cargo(nombre=nombre)
    db.session.add(cargo)
    db.session.commit()

    current_app.logger.info(f'Cargo con nombre {nombre} creado con exito')
    return jsonify({'message':'Cargo creado con exito', 'cargo':cargo.serialize()}), 201 


@bp.route('/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def obtener_cargo(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    cargo = Cargo.query.get(id)
    if not cargo:
        current_app.logger.warning(f'Cargo con id {id} no encontrado.')
        return jsonify({'message':'Cargo no encontrado'}), 404
    
    current_app.logger.info(f'ECargo con id {id} encontrado.')
    return jsonify(cargo.serialize())


@bp.route('/<int:id>', methods = ['PUT', 'PATCH'])
@token_required(user_type='admin')
def editar_cargo(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    cargo = Cargo.query.get(id)
    if not cargo:
        current_app.logger.warning(f'Cargo con id {id} no encontrado.')
        return jsonify({'message':'Cargo no encontrado'}), 404
    
    historiales = Historial.query.filter_by(cargo_id=cargo.id).all()
    data = request.get_json()
    if 'nombre' in data:
        cargo.nombre = data['nombre']
        if historiales:
            for historial in historiales:
                historial.nombre_cargo = data['nombre']
    db.session.commit()

    current_app.logger.info(f'Cargo con id {id} editado con exito.')
    return jsonify({'message':'Cargo actualizado con exito', 'cargo':cargo.serialize()})


@bp.route('/<int:id>', methods = ['DELETE'])
@token_required(user_type='admin')
def eliminar_cargo(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    cargo = Cargo.query.get(id)
    if not cargo:
        current_app.logger.warning(f'Cargo con id {id} no encontrado.')
        return jsonify({'message':'Cargo no encontrado'}), 404
    
    db.session.delete(cargo)
    db.session.commit()
    current_app.logger.info(f'Cargo con id {id} eliminado con exito.')
    return jsonify({'message':'Cargo eliminado con exito'})


@bp.route('/getAllCargos', methods = ['GET'])
@token_required(user_type='admin')
def get_all_cargos():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    cargos = Cargo.query.order_by(asc(Cargo.nombre)).all()
    if not cargos:
        current_app.logger.warning('Ningun cargo encontrado')
        return jsonify({'message':'Ningun cargo encontrado'}), 400
    else:
        cargos_serializados = [cargo.serialize() for cargo in cargos]
        current_app.logger.info('Cargos encontrados.')
        return jsonify({'cargos':cargos_serializados})