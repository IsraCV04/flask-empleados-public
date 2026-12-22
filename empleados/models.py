from empleados import db
from sqlalchemy import func, or_, case
from sqlalchemy.orm import relationship
import locale
import json
from .tiempo import ahora_mx

# Configurar la localización en español
locale.setlocale(locale.LC_TIME, 'es_ES.UTF-8')

TURNOS_VALIDOS = ('matutino', 'vespertino', 'nocturno')
TURNO_DEFAULT = 'matutino'


def normalizar_turno(valor, default=TURNO_DEFAULT):
    """Devuelve el turno en minúsculas. Lanza ValueError si no es uno de los válidos."""
    if valor is None or valor == '':
        return default
    turno = str(valor).strip().lower()
    if turno not in TURNOS_VALIDOS:
        raise ValueError(f'Turno inválido: {valor}. Debe ser uno de: {", ".join(TURNOS_VALIDOS)}')
    return turno


class Usuario(db.Model):
    __tablename__ = 'usuarios'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(200), unique=True, nullable=False)
    password = db.Column(db.Text, nullable=False)
    telefono = db.Column(db.String(15), nullable=False)
    tipo = db.Column(db.String(100), nullable=False)
    activo = db.Column(db.Boolean, nullable=False, default=False)
    autorizado = db.Column(db.Boolean, nullable=False, default=False)

    def serialize(self):
        return {
            'id':self.id,
            'name':self.name,
            'email':self.email,
            'password':self.password,
            'telefono':self.telefono,
            'tipo':self.tipo,
            'activo':self.activo,
            'autorizado':self.autorizado
        }


class Empleado(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(50), nullable=False)
    telefono = db.Column(db.String(20), nullable=False)
    correo = db.Column(db.String(100), nullable=False)
    fecha_nacimiento = db.Column(db.DateTime, nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    cargo_id = db.Column(db.Integer, db.ForeignKey('cargo.id'))
    fecha_ingreso_avs = db.Column(db.DateTime, nullable=True)
    talla_superior = db.Column(db.String(100), nullable=True)
    talla_inferior = db.Column(db.Float, nullable=True)
    alias = db.Column(db.String(100), nullable=True)
    contraseña = db.Column(db.Text, nullable=True)
    foto_perfil = db.Column(db.String(100), nullable=True)
    ine_frente = db.Column(db.String(100), nullable=True)
    ine_reverso = db.Column(db.String(100), nullable=True)

    cargo = db.relationship('Cargo', back_populates='empleados')
    historial = db.relationship('Historial', back_populates='empleado', cascade="all, delete-orphan")
    asistencias = db.relationship('Asistencia', back_populates='empleado')
    exentos_empleado = db.relationship('EmpleadoExento', back_populates='empleado')
   
    def calcular_edad(self):
        ahora = ahora_mx()
        return (ahora.year - self.fecha_nacimiento.year
                - ((ahora.month, ahora.day) < (self.fecha_nacimiento.month, self.fecha_nacimiento.day)))

    def ultima_calificacion(self):
        """Calificación del último proyecto en el que estuvo"""
        historial = (Historial.query
                     .filter(Historial.empleado_id == self.id,
                             Historial.calificacion.isnot(None))
                     .order_by(case((Historial.fecha_egreso.is_(None), 1), else_=0),
                               Historial.fecha_egreso.desc(),
                               Historial.id.desc())
                     .first())
        return historial.calificacion if historial else None

    def serialize(self):
        ahora = ahora_mx()
        proyectos_dict = {}

        for historial in self.historial:
            proyecto = historial.proyecto
            if proyecto is None:
                continue
            # El mismo empleado puede ocupar varias plazas en un proyecto: distinto
            # cargo en el mismo turno, o el mismo cargo en turnos distintos.
            pid = (proyecto.id, historial.cargo_id, historial.turno)

            info = proyectos_dict.get(pid)
            if info is None:
                info = {
                    'proyecto_id': proyecto.id,
                    'proyecto_nombre': proyecto.nombre,
                    'cargo_id': historial.cargo_id,
                    'cargo': historial.nombre_cargo,
                    'turno': historial.turno,
                    'fecha_inicio': proyecto.fecha_inicio.strftime('%d-%m-%Y') if proyecto.fecha_inicio else None,
                    'fecha_fin': proyecto.fecha_fin.strftime('%d-%m-%Y') if proyecto.fecha_fin else None,
                    'nombre_encargado': proyecto.nombre_encargado,
                    'nombre_locacion': proyecto.nombre_locacion,
                    'sueldo': historial.sueldo,
                    'tipo_sueldo': historial.tipo_sueldo,
                    'id_historial': historial.id,
                    'segmentos': [],
                    'calificacion': historial.calificacion,
                    '_ingreso': historial.fecha_ingreso,
                    '_egreso': historial.fecha_egreso,
                    '_estado': 'finalizado',
                }
                proyectos_dict[pid] = info
            else:
                # El rango mostrado abarca todos los segmentos del empleado en ese proyecto
                if historial.fecha_ingreso and (info['_ingreso'] is None
                                                or historial.fecha_ingreso < info['_ingreso']):
                    info['_ingreso'] = historial.fecha_ingreso
                if info['_egreso'] is not None:
                    info['_egreso'] = (None if historial.fecha_egreso is None
                                       else max(info['_egreso'], historial.fecha_egreso))

            if historial.segmento:
                segmento_info = {
                    'fecha_inicio': historial.segmento.fecha_inicio.strftime('%d-%m-%Y') if historial.segmento.fecha_inicio else None,
                    'fecha_fin': historial.segmento.fecha_fin.strftime('%d-%m-%Y') if historial.segmento.fecha_fin else None,
                }
                if segmento_info not in info['segmentos']:
                    info['segmentos'].append(segmento_info)

            # Estado del proyecto según ESTE historial. Gana el más "vigente".
            ya_empezo = historial.fecha_ingreso is None or historial.fecha_ingreso <= ahora
            sigue_vigente = historial.fecha_egreso is None or historial.fecha_egreso >= ahora
            if ya_empezo and sigue_vigente:
                info['_estado'] = 'actual'
            elif not ya_empezo and info['_estado'] != 'actual':
                info['_estado'] = 'programado'

        proyectos_actuales, proyectos_programados, proyectos_asignados = [], [], []
        for info in proyectos_dict.values():
            ingreso, egreso = info.pop('_ingreso'), info.pop('_egreso')
            estado = info.pop('_estado')
            info['fecha_ingreso'] = ingreso.strftime('%d-%m-%Y') if ingreso else None
            info['fecha_egreso'] = egreso.strftime('%d-%m-%Y') if egreso else None
            info['estado'] = estado

            if estado == 'actual':
                proyectos_actuales.append(info)
            elif estado == 'programado':
                proyectos_programados.append(info)
            else:
                proyectos_asignados.append(info)

        ultima_calificacion = self.ultima_calificacion()

        return {
            'id': self.id,
            'nombre': self.nombre,
            'telefono': self.telefono,
            'correo': self.correo,
            'fecha_nacimiento': self.fecha_nacimiento.strftime('%d-%m-%Y') if self.fecha_nacimiento else None,
            'edad': self.calcular_edad(),
            'activo': self.activo,
            'cargo': {'cargo_id': self.cargo.id, 'nombre_cargo': self.cargo.nombre} if self.cargo else None,
            'fecha_ingreso_avs': self.fecha_ingreso_avs.strftime('%d-%m-%Y') if self.fecha_ingreso_avs else None,
            'talla_superior': self.talla_superior,
            'talla_inferior': self.talla_inferior,
            'alias': self.alias,
            'proyectos_actuales': proyectos_actuales,
            'proyectos_programados': proyectos_programados,
            'proyectos_asignados': proyectos_asignados,
            'calificacion': ultima_calificacion,
        }


class Proyecto(db.Model):
    __tablename__ = 'proyecto'
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id'), nullable=False)
    nombre_encargado = db.Column(db.String(100), nullable=False)
    fecha_inicio = db.Column(db.DateTime, nullable=False)
    fecha_fin = db.Column(db.DateTime, nullable=True)
    locacion_id = db.Column(db.Integer, db.ForeignKey('locacion.id', ondelete='CASCADE'), nullable=False)
    nombre_locacion = db.Column(db.String(100), nullable=False)
    empleados = db.Column(db.Integer, nullable=True)
    activo = db.Column(db.Boolean, default=True, nullable=False)

    encargado = db.relationship('Empleado', backref=db.backref('proyecto_asignado', uselist=False))
    historial = relationship("Historial", back_populates="proyecto", cascade="all, delete-orphan")#Creamos relacion con Historial y le decimos que borre todos los registros asociados
    segmentos = db.relationship('Segmento', back_populates='proyecto_relacionado', cascade="all, delete-orphan")
    asistencias = db.relationship('Asistencia', back_populates='proyecto', cascade="all, delete-orphan")
    exentos_proyecto = db.relationship('EmpleadoExento', back_populates='proyecto', cascade="all, delete-orphan")

    def vigencia(self):
        if self.fecha_fin is None:
            return False
        return self.fecha_fin < ahora_mx()
    
    def contar_empleados_activos_en(self, fecha) -> int:
        return (
            db.session.query(func.count(func.distinct(Historial.empleado_id)))
            .join(Empleado, Empleado.id == Historial.empleado_id)
            .filter(
                Historial.proyecto_id == self.id,
                or_(Historial.fecha_egreso >= fecha, Historial.fecha_egreso.is_(None)),
                or_(Historial.fecha_ingreso <= fecha, Historial.fecha_ingreso.is_(None)),
                Empleado.activo.is_(True),
            )
            .scalar()
        ) or 0

    def contar_empleados_activos(self) -> int:
        return self.contar_empleados_activos_en(ahora_mx())

    def contar_plazas_ocupadas_en(self, fecha) -> int:
        """Plazas cubiertas, no personas: quien trabaja dos turnos ocupa dos plazas."""
        return (
            db.session.query(Historial.cargo_id, Historial.turno, Historial.empleado_id)
            .join(Empleado, Empleado.id == Historial.empleado_id)
            .filter(
                Historial.proyecto_id == self.id,
                or_(Historial.fecha_egreso >= fecha, Historial.fecha_egreso.is_(None)),
                or_(Historial.fecha_ingreso <= fecha, Historial.fecha_ingreso.is_(None)),
                Empleado.activo.is_(True),
            )
            .distinct()
            .count()
        )

    def contar_plazas_ocupadas(self) -> int:
        return self.contar_plazas_ocupadas_en(ahora_mx())

    def actualizar_empleados(self) -> int:
        self.empleados = self.contar_empleados_activos()
        return self.empleados

    def vacantes_pendientes(self):
        return (VacanteProgramada.query
                .filter_by(proyecto_id=self.id, estado='pendiente')
                .order_by(VacanteProgramada.fecha_disponible.asc())
                .all())

    def contar_empleados_programados(self, fecha=None) -> int:
        """Empleados con ingreso a futuro que todavía no empiezan en el proyecto."""
        fecha = fecha or ahora_mx()
        return (
            db.session.query(func.count(func.distinct(Historial.empleado_id)))
            .join(Empleado, Empleado.id == Historial.empleado_id)
            .filter(
                Historial.proyecto_id == self.id,
                Historial.fecha_ingreso > fecha,
                Empleado.activo.is_(True),
            )
            .scalar()
        ) or 0

    def contar_plazas_programadas(self, fecha=None) -> int:
        fecha = fecha or ahora_mx()
        return (
            db.session.query(Historial.cargo_id, Historial.turno, Historial.empleado_id)
            .join(Empleado, Empleado.id == Historial.empleado_id)
            .filter(
                Historial.proyecto_id == self.id,
                Historial.fecha_ingreso > fecha,
                Empleado.activo.is_(True),
            )
            .distinct()
            .count()
        )

    def serialize(self, incluir_vacantes=True):
        fecha_inicio_formateada = self.fecha_inicio.strftime('%d-%m-%Y') if self.fecha_inicio else None
        fecha_fin_formateada = self.fecha_fin.strftime('%d-%m-%Y') if self.fecha_fin else None
        segmentos_serializados = [
            {
                'id': segmento.id,
                'fecha_inicio': segmento.fecha_inicio.strftime('%d-%m-%Y') if segmento.fecha_inicio else None,
                'fecha_fin': segmento.fecha_fin.strftime('%d-%m-%Y') if segmento.fecha_fin else None
            }
            for segmento in self.segmentos
        ]
        datos = {
            'id':self.id,
            'nombre':self.nombre,
            'empleado_id':self.empleado_id,
            'nombre_encargado':self.nombre_encargado,
            'fecha_inicio':fecha_inicio_formateada,
            'fecha_fin':fecha_fin_formateada,
            'locacion':self.locacion_id,
            'nombre_locacion':self.nombre_locacion,
            'empleados_actuales':self.contar_empleados_activos(),
            'empleados_programados': self.contar_empleados_programados(),
            'plazas_ocupadas': self.contar_plazas_ocupadas(),
            'plazas_programadas': self.contar_plazas_programadas(),
            'activo':self.activo,
            'finalizo':self.vigencia(),
            'segmentos': segmentos_serializados
        }
        if incluir_vacantes:
            pendientes = self.vacantes_pendientes()
            datos['vacantes_pendientes'] = len(pendientes)
            datos['vacantes'] = [v.serialize() for v in pendientes]
        return datos


class Locacion(db.Model):
    __tablename__ = 'locacion'
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    direccion = db.Column(db.String(200), nullable=False)
    latitud = db.Column(db.Float, nullable=False)
    longitud = db.Column(db.Float, nullable=False)

    proyectos = relationship("Proyecto", backref="locacion", cascade="all, delete-orphan") #Creamos relacion con Proyecto y le decimos que borre todos los registros asociados

    def serialize(self):
        return {
            'id':self.id,
            'nombre':self.nombre,
            'direccion':self.direccion,
            'latitud':self.latitud,
            'longitud':self.longitud
        }


class Historial(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id', ondelete='CASCADE'), nullable=False)
    nombre_empleado = db.Column(db.String(100), nullable=False)
    alias = db.Column(db.String(100), nullable=True)
    proyecto_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='CASCADE'), nullable=False)
    nombre_proyecto = db.Column(db.String(100), nullable=False)
    cargo_id = db.Column(db.Integer, db.ForeignKey('cargo.id', ondelete='CASCADE'), nullable=False)
    segmento_id = db.Column(db.Integer, db.ForeignKey('segmento.id', ondelete='CASCADE'), nullable=True)
    nombre_cargo = db.Column(db.String(100), nullable=False)
    fecha_ingreso = db.Column(db.DateTime, nullable=True)
    fecha_egreso = db.Column(db.DateTime, nullable=True)
    calificacion = db.Column(db.Integer, nullable=True)
    sueldo = db.Column(db.Float, nullable=True) 
    tipo_sueldo = db.Column(db.String(50), nullable=True)
    turno = db.Column(db.String(20), nullable=False, default=TURNO_DEFAULT,
                      server_default=TURNO_DEFAULT, index=True)

    __table_args__ = (db.Index('ix_historial_asignacion', 'proyecto_id', 'turno', 'cargo_id'),)

    cargo = db.relationship('Cargo', back_populates='historiales')
    proyecto = db.relationship('Proyecto', back_populates='historial')
    segmento = db.relationship('Segmento', back_populates='historiales') 
    empleado = db.relationship('Empleado', back_populates='historial')

    def serialize(self):
        fecha_ingreso_formateada = self.fecha_ingreso.strftime('%d-%m-%Y') if self.fecha_ingreso else None
        fecha_egreso_formateada = self.fecha_egreso.strftime('%d-%m-%Y') if self.fecha_egreso else None

        segmento_info = self.segmento.serialize() if self.segmento else None
        return {
            'id':self.id,
            'empleado_id':self.empleado_id,
            'nombre_empleado':self.nombre_empleado,
            'alias':self.alias,
            'proyecto_id':self.proyecto_id,
            'nombre_proyecto':self.nombre_proyecto,
            'cargo_id': self.cargo_id,
            'nombre_cargo':self.nombre_cargo,
            'fecha_ingreso':fecha_ingreso_formateada,
            'fecha_egreso':fecha_egreso_formateada,
            'calificacion':self.calificacion,
            'sueldo':self.sueldo,
            'segmentos': segmento_info,
            'tipo_sueldo':self.tipo_sueldo,
            'turno':self.turno
        }


class Cargo(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)

    empleados = db.relationship('Empleado', back_populates='cargo', cascade="all, delete-orphan")
    historiales = db.relationship('Historial', back_populates='cargo', cascade="all, delete-orphan")

    def serialize(self):
        return {
            'id': self.id,
            'nombre': self.nombre
        }
    

class ProyectoCargoSlot(db.Model):
    __tablename__ = 'proyecto_cargo_slot'
    id = db.Column(db.Integer, primary_key=True)
    proyecto_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='CASCADE'), nullable=False)
    cargo_id = db.Column(db.Integer, db.ForeignKey('cargo.id', ondelete='CASCADE'), nullable=False)
    cantidad = db.Column(db.Integer, nullable=False, default=1)
    __table_args__ = (db.UniqueConstraint('proyecto_id', 'cargo_id',
                                          name='uq_proyecto_cargo'),)


    proyecto = db.relationship('Proyecto', backref=db.backref('cargos_planeados', cascade='all, delete-orphan'))
    cargo = db.relationship('Cargo')

    def _asignaciones(self, fecha, incluir_futuras):
        """Pares (empleado, turno) que ocupan este cargo en el proyecto.

        La plantilla se planea por proyecto, no por turno: el turno se elige al asignar
        a cada persona, así que quien cubre dos turnos del mismo cargo ocupa dos plazas.
        """
        condiciones = [
            Historial.proyecto_id == self.proyecto_id,
            Historial.cargo_id == self.cargo_id,
            Empleado.activo.is_(True),
            or_(Historial.fecha_egreso.is_(None), Historial.fecha_egreso >= fecha),
        ]
        if not incluir_futuras:
            condiciones.append(or_(Historial.fecha_ingreso.is_(None),
                                   Historial.fecha_ingreso <= fecha))
        return (db.session.query(Historial.empleado_id, Historial.turno)
                .join(Empleado, Empleado.id == Historial.empleado_id)
                .filter(*condiciones)
                .distinct())

    def llenos_en(self, fecha) -> int:
        return self._asignaciones(fecha, incluir_futuras=False).count()

    def asignados_desde(self, fecha) -> int:
        """Plazas de este cargo comprometidas desde la fecha dada en adelante —
        incluye a los que aún no entran."""
        return self._asignaciones(fecha, incluir_futuras=True).count()

    def vacantes_en(self, fecha) -> int:
        return max(0, (self.cantidad or 0) - self.llenos_en(fecha))

    def ocupacion_por_turno(self, fecha) -> dict:
        """Cómo quedaron repartidas las plazas ya asignadas. Es resultado, no plan:
        sirve para ver qué turnos siguen descubiertos."""
        conteo = {turno: 0 for turno in TURNOS_VALIDOS}
        for _, turno in self._asignaciones(fecha, incluir_futuras=True):
            if turno in conteo:
                conteo[turno] += 1
        return conteo

    def serialize(self, fecha=None):
        fecha = fecha or ahora_mx()
        llenos = self.asignados_desde(fecha)
        return {
            'id': self.id,
            'cargo_id': self.cargo_id,
            'cargo_nombre': self.cargo.nombre if self.cargo else None,
            'cantidad': self.cantidad,
            'llenos': llenos,
            'vacantes': max(0, (self.cantidad or 0) - llenos),
            'ocupacion_por_turno': self.ocupacion_por_turno(fecha)
        }
    

class Segmento(db.Model):
    __tablename__ = 'segmento'
    id = db.Column(db.Integer, primary_key=True)
    proyecto_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='CASCADE'), nullable=False)
    fecha_inicio = db.Column(db.DateTime, nullable=False)
    fecha_fin = db.Column(db.DateTime, nullable=False)

    proyecto_relacionado = db.relationship('Proyecto', back_populates='segmentos')
    historiales = db.relationship('Historial', back_populates='segmento', cascade="all, delete-orphan")

    def serialize(self):
        fecha_inicio_formateada = self.fecha_inicio.strftime('%d-%m-%Y') if self.fecha_inicio else None
        fecha_fin_formateada = self.fecha_fin.strftime('%d-%m-%Y') if self.fecha_fin else None
        return {
            'id': self.id,
            'proyecto_id': self.proyecto_id,
            'fecha_inicio': fecha_inicio_formateada,
            'fecha_fin': fecha_fin_formateada
        }  
    

class TokenValidacion(db.Model):
    __tablename__ = 'tokens_validacion'
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(100), nullable=False, unique=True)
    email = db.Column(db.String(200), nullable=False)
    fecha_expiracion = db.Column(db.DateTime, nullable=False)

    def is_valid(self):
        now = ahora_mx() 
        return now < self.fecha_expiracion
    

class TokenRecuperacion(db.Model):
    __tablename__ = 'tokens_recuperacion'
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(100), nullable=False, unique=True)
    email = db.Column(db.String(200), nullable=False)
    fecha_expiracion = db.Column(db.DateTime, nullable=False)

    def is_valid(self):
        now = ahora_mx()
        return now < self.fecha_expiracion
    

class Asistencia(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id'), nullable=False)
    proyecto_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='CASCADE'), nullable=False)
    fecha = db.Column(db.DateTime, nullable=False)
    presente = db.Column(db.Boolean, nullable=False)
    latitud = db.Column(db.Float, nullable=True)
    longitud = db.Column(db.Float, nullable=True)
    dispositivo_id = db.Column(db.String(100), nullable=False)

    # Relaciones con Empleado y Proyecto
    empleado = db.relationship('Empleado', back_populates='asistencias')
    proyecto = db.relationship('Proyecto', back_populates='asistencias')  

    def serialize(self):
        # Buscar el historial correspondiente para obtener el cargo en el proyecto
        historial = (
            Historial.query
            .filter_by(empleado_id=self.empleado_id, proyecto_id=self.proyecto_id)
            .order_by(Historial.fecha_ingreso.desc()) 
            .first()
        )

        fecha_formateada = self.fecha.strftime('%d-%m-%Y %H:%M:%S') if self.fecha else None
        return {
            'id': self.id,
            'empleado_id': self.empleado_id,
            'proyecto_id': self.proyecto_id,
            'fecha': fecha_formateada,
            'presente': self.presente,
            'latitud': self.latitud,
            'longitud': self.longitud,
            'nombre_empleado':self.empleado.nombre,
            'cargo':historial.nombre_cargo if historial else None,
            'dispositivo_id': self.dispositivo_id
        }  


class EmpleadoExento(db.Model):
    __tablename__ = 'empleado_exento'
    id = db.Column(db.Integer, primary_key=True)
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id'), nullable=False)
    proyecto_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='CASCADE'), nullable=False)

    empleado = db.relationship('Empleado', back_populates='exentos_empleado')
    proyecto = db.relationship('Proyecto', back_populates='exentos_proyecto')  

    def serialize(self):
        return {
            'id': self.id,
            'proyecto_id': self.proyecto_id,
            'empleado_id': self.empleado_id
        }  


class VacanteProgramada(db.Model):
    __tablename__ = 'vacante_programada'
    id = db.Column(db.Integer, primary_key=True)

    # Dónde queda el hueco
    proyecto_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='CASCADE'), nullable=False)
    cargo_id = db.Column(db.Integer, db.ForeignKey('cargo.id', ondelete='CASCADE'), nullable=False)
    segmento_id = db.Column(db.Integer, db.ForeignKey('segmento.id', ondelete='SET NULL'), nullable=True)
    turno = db.Column(db.String(20), nullable=False, default=TURNO_DEFAULT,
                      server_default=TURNO_DEFAULT)

    # Quién lo deja y por qué
    empleado_saliente_id = db.Column(db.Integer, db.ForeignKey('empleado.id', ondelete='SET NULL'), nullable=True)
    nombre_empleado_saliente = db.Column(db.String(100), nullable=True)
    historial_origen_id = db.Column(db.Integer, db.ForeignKey('historial.id', ondelete='SET NULL'), nullable=True)
    proyecto_destino_id = db.Column(db.Integer, db.ForeignKey('proyecto.id', ondelete='SET NULL'), nullable=True)
    nombre_proyecto_destino = db.Column(db.String(100), nullable=True)

    # Desde cuándo está libre el puesto = día en que el empleado entra al proyecto destino
    fecha_disponible = db.Column(db.DateTime, nullable=False)
    # Hasta cuándo dura el hueco = la última fecha que cubría el que se va
    # (fin del último segmento que le quedaba, o fecha_fin del proyecto). Puede ser NULL.
    fecha_fin_cobertura = db.Column(db.DateTime, nullable=True)
    # JSON con los ids de los segmentos que quedan por cubrir, en orden.
    # NULL/vacío = el proyecto no maneja segmentos y se cubre el rango completo.
    segmentos_afectados = db.Column(db.Text, nullable=True)

    # Para prellenar el formulario de cobertura
    sueldo_referencia = db.Column(db.Float, nullable=True)
    tipo_sueldo_referencia = db.Column(db.String(50), nullable=True)

    # pendiente | cubierta | descartada
    estado = db.Column(db.String(20), nullable=False, default='pendiente')
    # recorte_por_cambio (se fue a media asignación) | segmento_cancelado (ya no vendrá a ese segmento)
    motivo = db.Column(db.String(30), nullable=False, default='recorte_por_cambio')
    empleado_entrante_id = db.Column(db.Integer, db.ForeignKey('empleado.id', ondelete='SET NULL'), nullable=True)
    historial_cobertura_id = db.Column(db.Integer, db.ForeignKey('historial.id', ondelete='SET NULL'), nullable=True)

    creada_en = db.Column(db.DateTime, nullable=False, default=ahora_mx)

    proyecto = db.relationship('Proyecto', foreign_keys=[proyecto_id],
                               backref=db.backref('vacantes_programadas', cascade='all, delete-orphan'))
    proyecto_destino = db.relationship('Proyecto', foreign_keys=[proyecto_destino_id])
    cargo = db.relationship('Cargo', foreign_keys=[cargo_id])
    empleado_saliente = db.relationship('Empleado', foreign_keys=[empleado_saliente_id])
    empleado_entrante = db.relationship('Empleado', foreign_keys=[empleado_entrante_id])

    def dias_restantes(self):
        return (self.fecha_disponible.date() - ahora_mx().date()).days

    def serialize(self):
        return {
            'id': self.id,
            'proyecto_id': self.proyecto_id,
            'proyecto_nombre': self.proyecto.nombre if self.proyecto else None,
            'cargo_id': self.cargo_id,
            'cargo_nombre': self.cargo.nombre if self.cargo else None,
            'segmento_id': self.segmento_id,
            'empleado_saliente_id': self.empleado_saliente_id,
            'nombre_empleado_saliente': self.nombre_empleado_saliente,
            'proyecto_destino_id': self.proyecto_destino_id,
            'nombre_proyecto_destino': self.nombre_proyecto_destino,
            'fecha_disponible': self.fecha_disponible.strftime('%d-%m-%Y') if self.fecha_disponible else None,
            'fecha_fin_cobertura': self.fecha_fin_cobertura.strftime('%d-%m-%Y') if self.fecha_fin_cobertura else None,
            'segmentos_afectados': json.loads(self.segmentos_afectados) if self.segmentos_afectados else [],
            'dias_restantes': self.dias_restantes(),
            'sueldo_referencia': self.sueldo_referencia,
            'tipo_sueldo_referencia': self.tipo_sueldo_referencia,
            'estado': self.estado,
            'motivo': self.motivo,
            'empleado_entrante_id': self.empleado_entrante_id,
            'nombre_empleado_entrante': self.empleado_entrante.nombre if self.empleado_entrante else None,
            'historial_cobertura_id': self.historial_cobertura_id,
            'mostrar_recordatorio': self.estado == 'pendiente',
            'turno': self.turno
        }