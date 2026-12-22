import os
from flask import request, jsonify, Blueprint, current_app
import jwt
from werkzeug.security import generate_password_hash, check_password_hash
from .models import Usuario, TokenValidacion, TokenRecuperacion
import pytz
import datetime
from empleados import db, mail
from functools import wraps
from flask_mail import Message
import random
from sqlalchemy import asc
from .tiempo import ahora_mx

bp = Blueprint('usuario', __name__, url_prefix = '/usuario')

def generate_numeric_token(length=6):
    return ''.join([str(random.randint(0, 9)) for _ in range(length)])


def token_required(user_type):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            auth_header = request.headers.get('Authorization')  # Obtenemos la cabecera de autorización

            if not auth_header:
                return jsonify({'message': 'Token es necesario!'}), 403

            try:
                token = auth_header.split(" ")[1]
                # Verificar qué tipo de token se está utilizando
                if user_type == 'empleado':
                    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_EMPLEADOS'], algorithms=["HS256"])
                elif user_type == 'admin':
                    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_ADMINS'], algorithms=["HS256"])
                elif user_type == 'encargado':                                          
                    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_ENCARGADOS'], algorithms=["HS256"])
                else:
                    return jsonify({'message': 'Rol no válido!'}), 403
   
            except jwt.ExpiredSignatureError:
                return jsonify({'message': 'Token ha expirado!'}), 403
            except jwt.InvalidTokenError:
                return jsonify({'message': 'Token inválido!'}), 403
            
            return f(*args, **kwargs)
        return decorated
    return decorator


@bp.route('/<int:id>', methods = ['GET'])
@token_required(user_type='admin')
def get_user(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    usuario = Usuario.query.get(id)
    if not usuario:
        current_app.logger.warning(f"Usuario con ID {id} no encontrado")
        return jsonify({'message':'Usuario no encontrado'}), 404
    return jsonify(usuario.serialize())


@bp.route('/<int:id>', methods = ['DELETE'])
@token_required(user_type='admin')
def delete_user(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    # Obtener el token del encabezado de autorización
    auth_header = request.headers.get('Authorization')
    token = auth_header.split(" ")[1]
    
    # Decodificar el token para obtener el id del empleado
    decoded = jwt.decode(token, current_app.config['JWT_SECRET_KEY_ADMINS'], algorithms=["HS256"])
    admin_id = decoded['id']

    if admin_id == 2:
        usuario = Usuario.query.get(id)
        if not usuario:
            current_app.logger.warning(f"Usuario con ID {id} no encontrado")
            return jsonify({'message':'Usuario no encontrado'}), 404
        
        db.session.delete(usuario)
        db.session.commit()

        current_app.logger.info(f"Usuario con ID {id} eliminado con éxito")
        return jsonify({'message':'Usuario eliminado con exito'})
    else:
        current_app.logger.info(f"Usuario con ID {admin_id} no puede eliminar a otro usuario")
        return jsonify({'message':'Usuario con sesion iniciada no puede eliminar a otro usuario'}), 403


@bp.route('/register', methods=['POST'])
def register():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    data     = request.get_json()
    name     = data.get('name')
    email    = data.get('email')
    password = data.get('password')
    telefono = data.get('telefono')
    tipo     = data.get('tipo')  # 'admin' 

    # Validación de campos
    if not all([name, email, password, telefono, tipo]):
        return jsonify({'message': 'Todos los campos son obligatorios'}), 400

    # Validar que el tipo sea válido
    if tipo not in ['admin']:
        return jsonify({'message': 'Tipo de usuario no válido'}), 400

    # Verificar email duplicado
    if Usuario.query.filter_by(email=email).first():
        current_app.logger.warning(f'Email ya registrado: {email}')
        return jsonify({'message': 'Email ya registrado'}), 409

    # Crear usuario
    nuevo_usuario = Usuario(
        name=name,
        email=email,
        password=generate_password_hash(password),
        telefono=telefono,
        tipo=tipo,
        autorizado=False,
        activo=False
    )

    # Crear token de validación
    token_val        = generate_numeric_token()
    fecha_expiracion = ahora + datetime.timedelta(minutes=60)
    token_validacion = TokenValidacion(
        token=token_val,
        email=email,
        fecha_expiracion=fecha_expiracion
    )

    db.session.add(nuevo_usuario)
    db.session.add(token_validacion)
    db.session.commit()

    # Notificar al jefe
    fecha_fmt = fecha_expiracion.strftime('%Y-%m-%d %H:%M')
    msg = Message(
        f'Solicitud de registro — {tipo.capitalize()}',
        body=(
            f'Nombre: {name}\nCorreo: {email}\n\n'
            f'Solicitó registrarse como {tipo}.\n\n'
            f'Token de validación: {token_val}\n'
            f'Expira: {fecha_fmt}'
        ),
        sender=os.environ.get('MAIL_USERNAME'),
        recipients=[os.environ.get('MAIL_JEFE')]
    )
    mail.send(msg)

    current_app.logger.info(f'Registro de {tipo} {email} enviado. Token al jefe.')
    return jsonify({'message': 'Registro enviado. Esperando aprobación'}), 200
    

@bp.route('/getToken', methods = ['POST'])
def get_token():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    ahora = ahora_mx()

    data = request.get_json()
    email = data['email']

    if not email:
        current_app.logger.warning('Email faltante.')
        return jsonify({'message': 'Email obligatorios'}), 400

    user = Usuario.query.filter_by(email=email).first()
    current_app.logger.info(f'Verificando si existe el usuario con correo {email}.')
    if user:
        token = generate_numeric_token()
        fecha_expiracion = ahora + datetime.timedelta(minutes=60)
        token_validacion = TokenValidacion(token=token, email=email, fecha_expiracion=fecha_expiracion)
        db.session.add(token_validacion)
        db.session.commit()
        fecha_expiracion_formateada = fecha_expiracion.strftime('%d-%m-%Y %H:%M')
        msg = Message(
            'Intento de registro', #Asunto
            body=f'Nombre: {user.name} \nCorreo: {email} \n\nIntentó registrarse como {user.tipo}.\n\nToken de validación: {token}. \n\nEste token expira en una hora: {fecha_expiracion_formateada}',
            sender=os.environ.get('MAIL_USERNAME'),
            recipients=[os.environ.get('MAIL_JEFE')]
        )
        mail.send(msg)
        current_app.logger.info('Token enviado al correo.')
        return jsonify({'message': 'Esperando aprobación'}), 200
    else:
        current_app.logger.warning('Usuario no encontrado.')
        return jsonify({'message':'Usuario no encontrado'}), 404
        
    
@bp.route('/validate/<token>', methods=['GET'])
def validate_token(token):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    token_validacion = TokenValidacion.query.filter_by(token=token).first()

    if token_validacion is None:
        current_app.logger.warning(f'Token {token} invalido.')
        return jsonify({'message': 'Token inválido'}), 404

    if not token_validacion.is_valid():
        current_app.logger.warning(f'Token {token} expirado.')
        return jsonify({'message': 'Token expirado'}), 400

    user = Usuario.query.filter_by(email=token_validacion.email).first()
    if user is None:
        current_app.logger.warning(f'Usuario con email {user.email} no encontrado.')
        return jsonify({'message': 'Usuario no encontrado'}), 404

    user.autorizado = True
    user.activo = True
    tokens = TokenValidacion.query.filter_by(email=user.email).all()
    for token in tokens:
        db.session.delete(token)
    db.session.commit()

    current_app.logger.info(f'Usuario con correo {user.email} validado.')
    return jsonify({'message': 'Usuario validado con éxito'}), 200


@bp.route('/login', methods=['POST'])
def login():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    auth = request.get_json()
    email    = auth.get('email')
    password = auth.get('password')

    user = Usuario.query.filter_by(email=email).first()

    if user is None or not check_password_hash(user.password, password):
        current_app.logger.warning(f'Credenciales incorrectas para {email}.')
        return jsonify({'message': 'Email o contraseña incorrectos'}), 401

    if not user.autorizado:
        return jsonify({'message': 'Cuenta pendiente de aprobación'}), 403

    if not user.activo:
        return jsonify({'message': 'Cuenta desactivada'}), 403

    # Elegir la clave correcta según el tipo
    if user.tipo == 'Administrador':
        secret = current_app.config['JWT_SECRET_KEY_ADMINS']
    else:
        return jsonify({'message': 'Rol no válido'}), 403

    token = jwt.encode(
        {
            'email': email,
            'id': user.id,
            'tipo': user.tipo
        },
        secret,
        algorithm='HS256'
    )

    current_app.logger.info(f'Login exitoso para {user.tipo} {email}.')
    return jsonify({
        'token': token,
        'tipo': user.tipo,
        'autorizado': user.autorizado,
        'nombre': user.name
    }), 200


@bp.route('/<int:id>', methods = ('PATCH', 'PUT'))
@token_required(user_type='admin')
def profile(id):
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')

    user = Usuario.query.get(id)
    if not user:
        current_app.logger.warning(f'Usuario con id {id} no encontrado.')
        return jsonify({'message':'Usuario no encontrado'}), 404
    
    data = request.get_json()
    if 'username' in data:
        user.username = data['username']
    if 'email' in data:
        email = data['email']
        user_email = Usuario.query.filter_by(email = email).first()
        if user_email:
            current_app.logger.warning(f'Email {email} ya registrado.')
            return jsonify({'message':'Email ya registrado'}), 404
        user.email=email
    if 'password' in data:
        password = data['password']
        password=generate_password_hash(password)
        user.password = password
    if 'telefono' in data:
        user.telefono = data['telefono']
    if 'tipo' in data:
        user.tipo = data['tipo']
    if 'activo' in data:
        user.activo = data['activo']
    if 'autorizado' in data:
        user.autorizado = data['autorizado']
    
    db.session.commit()

    current_app.logger.info(f'Usuario con id {id} editado con exito.')
    return jsonify({'message':'Usuario editado con exito'})


@bp.route('/recuperar_contrasena', methods=['POST'])
def recuperar_contrasena():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    data = request.get_json()
    email = data['email']
    
    if not email:
        current_app.logger.warning('Email no dado.')
        return jsonify({'message': 'El correo electrónico es obligatorio'}), 400

    usuario = Usuario.query.filter_by(email=email).first()
    if not usuario:
        current_app.logger.warning(f'Correo {email} no encontrado.')
        return jsonify({'message': 'Correo electrónico no encontrado'}), 404

    current_app.logger.info(f'Usuario con correo {email} intentando recuperar contraseña.')
    token = generate_numeric_token()
    
    fecha_expiracion = ahora_mx() + datetime.timedelta(hours=1)

    token_recuperacion = TokenRecuperacion(token=token, email=email, fecha_expiracion=fecha_expiracion)
    db.session.add(token_recuperacion)
    db.session.commit()

    msg = Message(
        'Recuperación de Contraseña',
        body=f'Utiliza el siguiente token para recuperar tu contraseña: {token}',
        sender=os.environ.get('MAIL_USERNAME'),
        recipients=[email]
    )
    mail.send(msg)

    current_app.logger.warning(f'Token enviado al correo {email}.')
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

    user = Usuario.query.filter_by(email=token_recuperacion.email).first()
    current_app.logger.info(f'Buscando usuario con email {token_recuperacion.email}.')
    if not user:
        current_app.logger.warning(f'Usuario con email {token_recuperacion.email} no encontrado.')
        return jsonify({'message': 'Usuario no encontrado'}), 404

    hashed_password = generate_password_hash(nueva_contrasena)
    user.password = hashed_password
    db.session.commit()

    db.session.delete(token_recuperacion)
    db.session.commit()

    current_app.logger.info(f'Contraseña actualizada con exito.')
    return jsonify({'message': 'Contraseña actualizada con éxito'}), 200


@bp.route('/getAllUsers', methods=['GET'])
@token_required(user_type='admin')
def get_users():
    endpoint = request.url_rule.endpoint
    current_app.logger.info(f'Acceso al endpoint: {endpoint}.')
    
    usuarios = Usuario.query.order_by(asc(Usuario.name)).all()
    if len(usuarios) <= 0:
        current_app.logger.warning('Ningun usuario encontrado.')
        return jsonify({'message':'Ningun usuario encontrado'}), 400
    else:
        usuarios_serializados = [usuario.serialize() for usuario in usuarios]
        current_app.logger.info('Usuarios encontrados.')
        return jsonify({'usuarios':usuarios_serializados})