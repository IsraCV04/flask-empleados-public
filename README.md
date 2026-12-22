# API de Gestión de Empleados

API REST desarrollada con Flask para administrar empleados, proyectos, locaciones y asistencias. Usa autenticación con JWT, con claves separadas para administradores y empleados.

## Tecnologías

- Python y Flask
- SQLAlchemy y Flask-Migrate (Alembic)
- MySQL, mediante PyMySQL
- PyJWT para la autenticación
- Flask-Mail para el envío de correos
- Swagger UI para la documentación
- Gunicorn para despliegue en Linux

## Módulos

| Módulo | Contenido |
| --- | --- |
| `usuarios` | Usuarios y autenticación |
| `empleado` | Empleados |
| `empleado_exento` | Empleados exentos |
| `asistencia` | Asistencias |
| `tiempo` | Utilidades de tiempo |
| `proyecto` | Proyectos |
| `encargados` | Encargados de proyecto |
| `cargo` | Cargos |
| `historial` | Historial |
| `locacion` | Locaciones |
| `segmento` | Segmentos |

## Instalación

Requisitos: Python 3.9 o superior y una base de datos MySQL vacía.

```bash
git clone https://github.com/TU_USUARIO/NOMBRE_DEL_REPO.git
cd NOMBRE_DEL_REPO

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-linux.txt
```

## Configuración

Por seguridad, `config.py` no está incluido en el repositorio. Créalo en la raíz del proyecto:

```python
import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    SQLALCHEMY_DATABASE_URI = os.environ["DATABASE_URL"]
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    JWT_SECRET_KEY_ADMINS = os.environ["JWT_SECRET_KEY_ADMINS"]
    JWT_SECRET_KEY_EMPLEADOS = os.environ["JWT_SECRET_KEY_EMPLEADOS"]

    MAIL_SERVER = os.getenv("MAIL_SERVER", "localhost")
    MAIL_PORT = int(os.getenv("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER")
```

Después crea un archivo `.env`, también en la raíz, con tus propios valores:

```env
DATABASE_URL=mysql+pymysql://USUARIO:CONTRASENA@localhost:3306/NOMBRE_BD
JWT_SECRET_KEY_ADMINS=
JWT_SECRET_KEY_EMPLEADOS=
MAIL_SERVER=
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=
MAIL_PASSWORD=
MAIL_DEFAULT_SENDER=
```

Puedes generar cada clave JWT con:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

No subas `.env` ni `config.py` al repositorio.

## Base de datos

El repositorio no incluye versiones de migración. Genera la inicial a partir de los modelos y aplícala:

```bash
mkdir -p migrations/versions
flask --app empleados db migrate -m "Estado inicial"
flask --app empleados db upgrade
```

## Ejecución

```bash
python run.py
```

La API queda disponible en `http://localhost:8000`.

## Documentación de la API

Con la aplicación en ejecución, abre `http://localhost:8000/swagger`.

Los endpoints protegidos requieren el token en el encabezado:

```http
Authorization: Bearer <token>
```

## Estructura

```text
.
├── empleados/
│   ├── __init__.py          # Creación y configuración de la app
│   ├── models.py            # Modelos de la base de datos
│   ├── static/swagger.json  # Especificación de la API
│   └── ...                  # Módulos de la API
├── migrations/              # Configuración de Alembic
├── requirements-linux.txt
└── run.py                   # Punto de entrada
```
