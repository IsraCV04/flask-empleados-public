import pytz
from datetime import datetime

MX_TZ = pytz.timezone('America/Mexico_City')

def ahora_mx():
    """Ahora en hora local de México, sin tzinfo — igual a como se guarda en la BD."""
    return datetime.now(MX_TZ).replace(tzinfo=None)

def fin_del_dia(fecha):
    return fecha.replace(hour=23, minute=59, second=59, microsecond=0)

def inicio_del_dia(fecha):
    return fecha.replace(hour=0, minute=0, second=0, microsecond=0)