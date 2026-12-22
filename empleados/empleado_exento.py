from flask import request, jsonify, Blueprint, current_app
from .models import Proyecto, Empleado, EmpleadoExento
from .usuarios import token_required
from empleados import db

bp = Blueprint('empleado_exento', __name__, url_prefix = '/empleado_exento')

@bp.route('/crear/<int:proyecto_id>', methods=['POST'])
@token_required(user_type='admin')
def agregar_empleado_exento(proyecto_id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    empleado_ids = data.get('empleado_ids', [])

    proyecto = Proyecto.query.get(proyecto_id)
    current_app.logger.info(f'Buscando proyecto con id {proyecto_id}.')

    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado.')
        return jsonify({"error": "Proyecto no encontrado"}), 400
    
    for empleado_id in empleado_ids:
        empleado = Empleado.query.filter_by(id=empleado_id, activo=True).first()
        if not empleado:
            current_app.logger.warning(f'El empleado con id {empleado_id} no esta activo o no existe')
            return jsonify({'message': f'El empleado con id {empleado_id} no está activo o no existe'}),400
    
        empleado_exento = EmpleadoExento(
                        empleado_id = empleado.id,
                        proyecto_id = proyecto.id
                        )
        db.session.add(empleado_exento)
    db.session.commit()

    current_app.logger.info(f'Empleados exentos agregados.')
    return jsonify({'message': 'Empleados exentos agregados'}), 201


@bp.route('/eliminar', methods=['DELETE'])
@token_required(user_type='admin')
def delete_empleado_exento():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    data = request.get_json()
    empleado_id = data['empleado_id']
    proyecto_id = data['proyecto_id']

    empleado = Empleado.query.get(empleado_id)
    if not empleado:
        current_app.logger.warning(f'Empleado con id {empleado_id} no encontrado')
        return jsonify({"error": "Empleado no encontrado"}), 400
    
    proyecto = Proyecto.query.get(proyecto_id)
    if not proyecto:
        current_app.logger.warning(f'Proyecto con id {proyecto_id} no encontrado')
        return jsonify({"error": "Proyecto no encontrado"}), 400
    
    empleado_exento = EmpleadoExento.query.filter_by(empleado_id=empleado.id, proyecto_id=proyecto.id).first()
    if not empleado_exento:
        current_app.logger.warning(f'Empleado con id {empleado.id} no esta exento en proyecto con id {proyecto.id}')
        return jsonify({"error": "Empleado no exento en ese proyecto"}), 400
    
    db.session.delete(empleado_exento)
    db.session.commit()

    current_app.logger.info(f'Empleado con id {empleado.id} eliminado de lista exentos.')
    return jsonify({'message':'Empleado exento eliminado con exito'})


@bp.route('/getEmpleadosExentos', methods=['GET'])
@token_required(user_type='admin')
def get_empleados_exentos():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    empleados_exentos = EmpleadoExento.query.all()
    if not empleados_exentos:
        current_app.logger.warning('No hay empleados exentos')
        return jsonify({"error": "No hay empleados exentos"}), 400

    serialized_empleados_exentos = [empleado_exento.serialize() for empleado_exento in empleados_exentos]

    current_app.logger.info('Empleados exentos encontrados.')
    return jsonify({'empleados_exentos':serialized_empleados_exentos})