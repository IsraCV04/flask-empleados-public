from flask import request, jsonify, Blueprint, current_app
from .models import Historial, VacanteProgramada, normalizar_turno, Proyecto
from datetime import datetime, timedelta
from empleados import db
from .usuarios import token_required
from .tiempo import inicio_del_dia
from .empleado import validar_asignacion_disponible

bp = Blueprint('historial', __name__, url_prefix = '/historial')

@bp.route('/<int:id>', methods = ['PUT', 'PATCH'])
@token_required(user_type='admin')
def editar_historial(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    historial = Historial.query.get(id)
    if not historial:
        current_app.logger.warning(f'Historial con id {id} no encontrado.')
        return jsonify({'message':'Historial no encontrado'}), 404
    
    data = request.get_json()

    if 'fecha_ingreso' in data or 'fecha_egreso' in data:
        proyecto = db.session.get(Proyecto, historial.proyecto_id)
        if proyecto is None:
            return jsonify({'message': 'Proyecto no encontrado'}), 404

    if 'fecha_ingreso' in data:
        try:
            fecha_ingreso = datetime.strptime(data['fecha_ingreso'], '%d-%m-%Y')  # 00:00:00
        except (ValueError, TypeError):
            return jsonify({'message': 'Formato de fecha inválido, usa DD-MM-YYYY'}), 400

        if fecha_ingreso.date() < proyecto.fecha_inicio.date():
            current_app.logger.warning(
                f'Fecha de ingreso {fecha_ingreso.date()} menor a inicio del proyecto '
                f'{proyecto.id} ({proyecto.fecha_inicio.date()}) - historial {historial.id}'
            )
            return jsonify({'message': 'La fecha de ingreso no puede ser menor a la fecha de inicio del proyecto'}), 400

        historial.fecha_ingreso = fecha_ingreso

    if 'fecha_egreso' in data:
        try:
            fecha_egreso = datetime.strptime(data['fecha_egreso'], '%d-%m-%Y')
        except (ValueError, TypeError):
            return jsonify({'message': 'Formato de fecha inválido, usa DD-MM-YYYY'}), 400

        fecha_egreso = fecha_egreso.replace(hour=23, minute=59, second=59)

        if proyecto.fecha_fin and fecha_egreso.date() > proyecto.fecha_fin.date():
            current_app.logger.warning(
                f'Fecha de egreso {fecha_egreso.date()} mayor a fin del proyecto '
                f'{proyecto.id} ({proyecto.fecha_fin.date()}) - historial {historial.id}'
            )
            return jsonify({'message': 'La fecha de egreso no puede ser mayor a la fecha fin del proyecto'}), 400

        if historial.fecha_ingreso and fecha_egreso.date() < historial.fecha_ingreso.date():
            return jsonify({'message': 'La fecha de egreso no puede ser menor a la fecha de ingreso'}), 400

        historial.fecha_egreso = fecha_egreso
    # Sueldo, calificación y turno aplican a toda la plaza (todos los segmentos de esa
    # combinación empleado/proyecto/cargo/turno), no sólo al registro editado.
    def historiales_de_la_plaza():
        return Historial.query.filter_by(
            empleado_id=historial.empleado_id, proyecto_id=historial.proyecto_id,
            cargo_id=historial.cargo_id, turno=historial.turno).all()

    if 'calificacion' in data:
        for hermano in historiales_de_la_plaza():
            hermano.calificacion = data['calificacion']
    if 'sueldo' in data:
        for hermano in historiales_de_la_plaza():
            hermano.sueldo = data['sueldo']
    if 'turno' in data:
        try:
            nuevo_turno = normalizar_turno(data['turno'])
        except ValueError as e:
            return jsonify({'message': str(e)}), 400
        if nuevo_turno != historial.turno:
            hermanos = historiales_de_la_plaza()
            try:
                for hermano in hermanos:
                    validar_asignacion_disponible(
                        hermano.empleado, hermano.proyecto, hermano.cargo_id, nuevo_turno,
                        hermano.fecha_ingreso, hermano.fecha_egreso)
            except ValueError as e:
                current_app.logger.warning(f'Historial {id} no pudo cambiar de turno: {e}')
                return jsonify({'message': str(e)}), 400
            for hermano in hermanos:
                hermano.turno = nuevo_turno

    vacante = VacanteProgramada.query.filter_by(
        historial_origen_id=historial.id, estado='pendiente').first()
    if vacante:
        if historial.fecha_egreso is None:
            vacante.estado = 'descartada'          # ya no se va, no hay vacante
        else:
            vacante.fecha_disponible = inicio_del_dia(historial.fecha_egreso + timedelta(days=1))
            vacante.turno = historial.turno        # el hueco queda donde quedó la plaza
 
    db.session.commit()
    current_app.logger.info(f'Historial con id {id} actualizado con exito.')
    return jsonify({'message':'Historial actualizado con exito', 'historial':historial.serialize()})


@bp.route('/<int:id>', methods = ['DELETE'])
@token_required(user_type='admin')
def eliminar_historial(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    historial = Historial.query.get(id)
    if not historial:
        current_app.logger.warning(f'Historial con id {id} no encontrado.')
        return jsonify({'message':'Historial no encontrado'}), 404
    db.session.delete(historial)

    vacante = VacanteProgramada.query.filter_by(historial_cobertura_id=historial.id).first()
    if vacante:
        vacante.estado = 'pendiente'
        vacante.empleado_entrante_id = None
        vacante.historial_cobertura_id = None
        
    db.session.commit()
    
    current_app.logger.info(f'Historial con id {id} eliminado con exito.')
    return jsonify({'message':'Historial eliminado con exito'})
