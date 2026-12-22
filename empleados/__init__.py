import os
from flask import Flask,request,current_app
import jwt
from flask_swagger_ui import get_swaggerui_blueprint
from flask_sqlalchemy import SQLAlchemy
from flask_mail import Mail
from flask_migrate import Migrate
import logging
from logging.handlers import TimedRotatingFileHandler
import portalocker


db = SQLAlchemy()
mail = Mail()
migrate = Migrate()  

def create_app():

    #Crear app de flask
    app = Flask(__name__)
  
    app.config.from_object('config.Config')
    db.init_app(app)
    mail.init_app(app)

    class SafeRotatingFileHandler(TimedRotatingFileHandler):
        def _open(self):
            stream = super()._open()
            portalocker.lock(stream, portalocker.LOCK_EX)  # Exclusivo: solo un proceso puede escribir
            return stream

    # Configurar logging
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    LOG_DIR = os.path.join(BASE_DIR, 'logs')
    os.makedirs(LOG_DIR, exist_ok=True)

    if os.name == 'nt':
        handler = SafeRotatingFileHandler(os.path.join(LOG_DIR, 'app.log'),
                                          when='midnight', interval=1,
                                          backupCount=5, delay=True)
        handler.suffix = "%Y-%m-%d"
    else:
        handler = logging.StreamHandler()

    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s: %(message)s'))

    app.logger.handlers.clear()
    app.logger.setLevel(logging.DEBUG)
    app.logger.addHandler(handler)


    #Registrar vistas
    from empleados import locacion
    app.register_blueprint(locacion.bp)

    from empleados import proyecto
    app.register_blueprint(proyecto.bp)

    from empleados import empleado
    app.register_blueprint(empleado.bp)

    from empleados import usuarios
    app.register_blueprint(usuarios.bp)
    
    from empleados import cargo
    app.register_blueprint(cargo.bp)

    from empleados import historial
    app.register_blueprint(historial.bp)

    from empleados import segmento
    app.register_blueprint(segmento.bp)

    from empleados import asistencia
    app.register_blueprint(asistencia.bp)

    from empleados import empleado_exento
    app.register_blueprint(empleado_exento.bp)

    from empleados import encargados
    app.register_blueprint(encargados.bp)


    SWAGGER_URL="/swagger"
    API_URL="/static/swagger.json"

    swagger_ui_blueprint = get_swaggerui_blueprint(
        SWAGGER_URL,
        API_URL,
        config={
            'app_name': 'Access API'
        }
    )
    app.register_blueprint(swagger_ui_blueprint, url_prefix=SWAGGER_URL)


    #Migra los modelos automaticamente a la BD
    from .models import Empleado, Proyecto, Historial, Locacion, Segmento, Cargo, Usuario, TokenValidacion, Asistencia, EmpleadoExento, ProyectoCargoSlot, VacanteProgramada

    migrate.init_app(app, db)

    # Middleware de logging y validación del token
    @app.before_request
    def log_user_action():
        app.logger.info(f"ip: {request.remote_addr} - {request.method} {request.path}")

        auth_header = request.headers.get('Authorization')
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
            try:
                data = jwt.decode(token, app.config['JWT_SECRET_KEY_ADMINS'], algorithms=["HS256"])
                email = data['email']
                current_app.logger.info(f'Usuario {email} está ejecutando el endpoint {request.path}')
            except jwt.InvalidTokenError:
                current_app.logger.warning('Token inválido.')
        else:
            current_app.logger.info(f'Acceso al endpoint {request.path} sin autenticación')

    return app