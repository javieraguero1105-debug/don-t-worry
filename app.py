from datetime import datetime
from functools import wraps
from io import BytesIO
import os
from zoneinfo import ZoneInfo
from flask import Flask, render_template, redirect, url_for, request, flash, send_file, jsonify, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.lib import colors

app = Flask(__name__)
app.config['SECRET_KEY'] = 'cimafrut-clave-secreta-cambiar-en-produccion'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///cimafrut.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

def hora_local_argentina(fecha):
    if fecha.tzinfo is None:
        fecha = fecha.replace(tzinfo=ZoneInfo('UTC'))
    return fecha.astimezone(ZoneInfo('America/Argentina/Buenos_Aires'))

def ajustar_texto_pdf(texto, ancho, fuente, tamano):
    lineas = []
    linea = ''
    for caracter in str(texto):
        if linea and stringWidth(linea + caracter, fuente, tamano) > ancho:
            lineas.append(linea)
            linea = caracter
        else:
            linea += caracter
    if linea:
        lineas.append(linea)
    return lineas or ['']

VARIEDADES = {
    'Ciruela': ['D’Agen', 'D’Agen 707', 'President', 'Stanley', 'Sugar', 'Santa Rosa', 'Linda Rosa'],
    'Durazno': ['Elegant Lady', 'O’Henry', 'Bowen', 'Amarillo industrial'],
    'Pera': ['Williams', 'Packham’s Triumph', 'Beurré D’Anjou', 'Red Bartlett'],
    'Damasco': ['Royal', 'Tilton', 'Bandera Española', 'Royal Brillante'],
    'Uva': ['Malbec', 'Bonarda', 'Cabernet Sauvignon', 'Syrah', 'Criolla Grande', 'Pedro Giménez'],
    'Tomate': ['Roma', 'Perita', 'Redondo', 'Industria'],
}
FRUTAS = list(VARIEDADES.keys())
ROLES = {
    'administrador': 'Administrador',
    'general': 'Usuario general',
    'bascula': 'Báscula / Ingreso',
    'precios': 'Precios',
    'calidad': 'Control de calidad',
    'liquidaciones': 'Liquidaciones',
}

class Usuario(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    nombre = db.Column(db.String(120), default='')
    rol = db.Column(db.String(30), default='general', nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)

class Productor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    apellido = db.Column(db.String(100), nullable=False)
    dni = db.Column(db.String(30), unique=True, nullable=False)
    telefono = db.Column(db.String(50))
    email = db.Column(db.String(100))
    localidad = db.Column(db.String(100))
    activo = db.Column(db.Boolean, default=True, nullable=False)
    vales = db.relationship('Vale', back_populates='productor')
    liquidaciones = db.relationship('Liquidacion', back_populates='productor')
    ingresos = db.relationship('IngresoFruta', back_populates='productor')

class Precio(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    fruta = db.Column(db.String(100), nullable=False)
    variedad = db.Column(db.String(100), nullable=False)
    calidad = db.Column(db.String(50), nullable=False)
    precio_kg = db.Column(db.Float, nullable=False)
    fecha = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

class Liquidacion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    productor_id = db.Column(db.Integer, db.ForeignKey('productor.id'), nullable=False)
    fecha = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    subtotal = db.Column(db.Float, default=0, nullable=False)
    bonificacion = db.Column(db.Float, default=0, nullable=False)
    descuento = db.Column(db.Float, default=0, nullable=False)
    porcentaje_bonificacion = db.Column(db.Float, default=0, nullable=False)
    porcentaje_descuento = db.Column(db.Float, default=0, nullable=False)
    adelanto = db.Column(db.Float, default=0, nullable=False)
    total = db.Column(db.Float, default=0, nullable=False)
    monto_total = db.Column(db.Float, default=0, nullable=False)
    estado = db.Column(db.String(50), default='Pendiente', nullable=False)
    productor = db.relationship('Productor', back_populates='liquidaciones')
    vales = db.relationship('Vale', back_populates='liquidacion')
    pagos = db.relationship('PagoLiquidacion', back_populates='liquidacion', order_by='PagoLiquidacion.fecha', cascade='all, delete-orphan')

    @property
    def monto_pagado(self):
        return round(sum(pago.importe for pago in self.pagos), 2)

    @property
    def saldo_pendiente(self):
        return max(round(self.monto_total - self.monto_pagado, 2), 0)

class PagoLiquidacion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    liquidacion_id = db.Column(db.Integer, db.ForeignKey('liquidacion.id'), nullable=False)
    fecha = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    importe = db.Column(db.Float, nullable=False)
    tipo = db.Column(db.String(30), default='Pago', nullable=False)
    numero_recibo = db.Column(db.String(40), unique=True, nullable=False)
    liquidacion = db.relationship('Liquidacion', back_populates='pagos')

def registrar_pago(liquidacion, importe, tipo, fecha=None):
    fecha_pago = fecha or datetime.utcnow()
    siguiente_id = (db.session.query(db.func.max(PagoLiquidacion.id)).scalar() or 0) + 1
    pago = PagoLiquidacion(id=siguiente_id, liquidacion=liquidacion, importe=importe, tipo=tipo,
                           fecha=fecha_pago, numero_recibo=f'REC-{fecha_pago.year}-{siguiente_id:06d}')
    db.session.add(pago)
    db.session.flush()
    return pago

class Vale(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    numero = db.Column(db.String(50), unique=True, nullable=False)
    numero_lote = db.Column(db.String(50), nullable=False, default='')
    productor_id = db.Column(db.Integer, db.ForeignKey('productor.id'), nullable=False)
    fecha = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    fruta = db.Column(db.String(100), nullable=False)
    variedad = db.Column(db.String(100), nullable=False)
    kilos = db.Column(db.Float, nullable=False)
    calidad = db.Column(db.String(50), nullable=False)
    precio_kg = db.Column(db.Float, nullable=False)
    importe = db.Column(db.Float, nullable=False)
    estado = db.Column(db.String(50), default='Pendiente', nullable=False)
    liquidacion_id = db.Column(db.Integer, db.ForeignKey('liquidacion.id'))
    productor = db.relationship('Productor', back_populates='vales')
    liquidacion = db.relationship('Liquidacion', back_populates='vales')

class Envase(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(80), unique=True, nullable=False)
    peso_vacio = db.Column(db.Float, nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)

class IngresoFruta(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    productor_id = db.Column(db.Integer, db.ForeignKey('productor.id'), nullable=False)
    fecha = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    numero_lote = db.Column(db.String(50), nullable=False, default='')
    fruta = db.Column(db.String(100), nullable=False)
    variedad = db.Column(db.String(100), nullable=False)
    peso_bruto_camion = db.Column(db.Float, default=0, nullable=False)
    tara_camion = db.Column(db.Float, default=0, nullable=False)
    tara_envases = db.Column(db.Float, default=0, nullable=False)
    kilos_netos = db.Column(db.Float, default=0, nullable=False)
    observaciones = db.Column(db.Text, default='')
    calidad = db.Column(db.String(50), default='')
    puntuacion = db.Column(db.Integer, default=0)
    estado = db.Column(db.String(50), default='Pendiente de calidad', nullable=False)
    productor = db.relationship('Productor', back_populates='ingresos')
    envases = db.relationship('IngresoEnvase', back_populates='ingreso', cascade='all,delete-orphan')

class IngresoEnvase(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ingreso_id = db.Column(db.Integer, db.ForeignKey('ingreso_fruta.id'), nullable=False)
    envase_id = db.Column(db.Integer, db.ForeignKey('envase.id'), nullable=False)
    cantidad = db.Column(db.Integer, default=0, nullable=False)
    peso_total = db.Column(db.Float, default=0, nullable=False)
    ingreso = db.relationship('IngresoFruta', back_populates='envases')
    envase = db.relationship('Envase')

@login_manager.user_loader
def cargar_usuario(uid):
    return db.session.get(Usuario, int(uid))

@app.template_filter('moneda')
def moneda(v):
    return f'${float(v or 0):,.2f}'

@app.template_filter('kg')
def kg(v):
    return f'{float(v or 0):,.2f} kg'

@app.context_processor
def globals_template():
    return {'ROLES': ROLES, 'FRUTAS': FRUTAS, 'VARIEDADES': VARIEDADES}

def parse_nonnegative_float(value, label):
    try:
        n = float(str(value or '').replace(',', '.'))
    except (TypeError, ValueError):
        raise ValueError(f'{label} debe ser un número válido.')
    if n < 0:
        raise ValueError(f'{label} no puede ser negativo.')
    return n

def validar_email(email):
    if not email: return True
    import re
    return bool(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email))

def validar_productor_form(form, existente=None):
    nombre = form.get('nombre', '').strip()
    apellido = form.get('apellido', '').strip()
    dni = ''.join(ch for ch in form.get('dni', '').strip() if ch.isdigit())
    telefono = form.get('telefono', '').strip()
    email = form.get('email', '').strip()
    localidad = form.get('localidad', '').strip()
    if not nombre or not apellido or not dni: raise ValueError('Nombre, apellido y DNI/CUIT son obligatorios.')
    if len(dni) not in (7, 8, 11): raise ValueError('El DNI/CUIT debe contener 7, 8 u 11 dígitos.')
    if telefono and not all(ch.isdigit() or ch in '+- ()' for ch in telefono): raise ValueError('El teléfono contiene caracteres no válidos.')
    if not validar_email(email): raise ValueError('El email no tiene un formato válido.')
    q = Productor.query.filter_by(dni=dni)
    if existente: q = q.filter(Productor.id != existente.id)
    if q.first(): raise ValueError('Ya existe un productor con ese DNI/CUIT.')
    return nombre, apellido, dni, telefono, email, localidad

def roles_requeridos(*roles):
    def deco(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated: return login_manager.unauthorized()
            if not current_user.activo: logout_user(); flash('Usuario desactivado.', 'error'); return redirect(url_for('login'))
            if current_user.rol not in roles and current_user.rol != 'administrador':
                return render_template('datos_cargados.html', titulo="Acceso restringido", mensaje="Operación completada con éxito. No tenés permisos para acceder a esta área administrativa.")
            return view(*args, **kwargs)
        return wrapped
    return deco

@app.before_request
def bloquear_inactivos():
    if current_user.is_authenticated and not current_user.activo and request.endpoint not in ('logout', 'login', 'static'):
        logout_user()
        return redirect(url_for('login'))

@app.route('/', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated: return redirect(url_for('dashboard'))
    if request.method == 'POST':
        u = request.form.get('usuario', '').strip()
        p = request.form.get('password', '')
        user = Usuario.query.filter_by(usuario=u).first()
        if user and user.activo and check_password_hash(user.password, p):
            login_user(user)
            return redirect(url_for('dashboard'))
        flash('Usuario o contraseña incorrectos.', 'error')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html',
                           productores=Productor.query.filter_by(activo=True).count(),
                           vales=Vale.query.count(),
                           liquidaciones=Liquidacion.query.count(),
                           total_kilos=db.session.query(db.func.sum(Vale.kilos)).scalar() or 0)

@app.route('/api/variedades/<fruta>')
@login_required
def api_variedades(fruta):
    return jsonify(VARIEDADES.get(fruta, []))

# -------- INGRESO Y TARA --------
@app.route('/ingreso-fruta', methods=['GET', 'POST'])
@roles_requeridos('bascula', 'general')
def ingreso_fruta():
    productores = Productor.query.filter_by(activo=True).order_by(Productor.apellido, Productor.nombre).all()
    envases = Envase.query.filter_by(activo=True).order_by(Envase.nombre).all()
    if request.method == 'POST':
        try:
            productor_id = int(request.form.get('productor_id', ''))
            bruto = parse_nonnegative_float(request.form.get('peso_bruto_camion'), 'El peso bruto')
            tara_camion = parse_nonnegative_float(request.form.get('tara_camion'), 'La tara del camión')
        except (ValueError, TypeError) as e:
            flash(str(e), 'error')
            return redirect(url_for('ingreso_fruta'))
        lote = request.form.get('numero_lote', '').strip().upper()
        fruta = request.form.get('fruta', '').strip()
        variedad = request.form.get('variedad', '').strip()
        if not lote or len(lote) > 50 or not lote.replace('-', '').replace('/', '').replace('_', '').isalnum():
            flash('Ingresá un número de lote válido (hasta 50 caracteres alfanuméricos).', 'error')
            return redirect(url_for('ingreso_fruta'))
        if IngresoFruta.query.filter_by(numero_lote=lote).first():
            flash('Ese número de lote ya está registrado. Usá un lote diferente.', 'error')
            return redirect(url_for('ingreso_fruta'))
        if fruta not in VARIEDADES or variedad not in VARIEDADES[fruta]:
            flash('Seleccioná una fruta y una variedad válidas.', 'error')
            return redirect(url_for('ingreso_fruta'))
        productor = db.session.get(Productor, productor_id)
        if not productor or bruto <= 0 or tara_camion < 0:
            flash('Los datos de peso o productor no son válidos.', 'error')
            return redirect(url_for('ingreso_fruta'))
        ingreso = IngresoFruta(productor_id=productor_id, numero_lote=lote, fruta=fruta, variedad=variedad,
                               peso_bruto_camion=bruto, tara_camion=tara_camion,
                               observaciones=request.form.get('observaciones', '').strip())
        total_envases = 0.0
        for env in envases:
            raw = request.form.get(f'envase_{env.id}', '0') or '0'
            try:
                cantidad = int(raw)
            except ValueError:
                flash(f'La cantidad de {env.nombre} debe ser un número entero.', 'error')
                return redirect(url_for('ingreso_fruta'))
            if cantidad < 0:
                flash(f'La cantidad de {env.nombre} no puede ser negativa.', 'error')
                return redirect(url_for('ingreso_fruta'))
            peso = cantidad * env.peso_vacio
            if cantidad: ingreso.envases.append(IngresoEnvase(envase=env, cantidad=cantidad, peso_total=peso))
            total_envases += peso
        neto = bruto - tara_camion - total_envases
        if neto <= 0:
            flash('La tara del camión y de los envases no puede superar el peso bruto.', 'error')
            return redirect(url_for('ingreso_fruta'))
        ingreso.tara_envases = total_envases
        ingreso.kilos_netos = neto
        db.session.add(ingreso)
        db.session.commit()
        
        if current_user.rol in ['bascula']:
            return render_template('datos_cargados.html', titulo="Ingreso del producto completado", mensaje=f"Los datos del lote {ingreso.numero_lote} fueron registrados con éxito.")
        return redirect(url_for('control_calidad', ingreso_id=ingreso.id))
    return render_template('ingreso_fruta.html', productores=productores, envases=envases)

@app.route('/envases')
@roles_requeridos('bascula', 'general')
def envases():
    return render_template('envases.html', envases=Envase.query.order_by(Envase.nombre).all())

@app.route('/envases/nuevo', methods=['GET', 'POST'])
@roles_requeridos('bascula', 'general')
def nuevo_envase():
    if request.method == 'POST':
        nombre = request.form['nombre'].strip()
        try:
            peso = float(request.form['peso_vacio'].replace(',', '.'))
        except ValueError:
            flash('Peso inválido.', 'error')
            return redirect(url_for('nuevo_envase'))
        if not nombre or peso < 0:
            flash('Completá correctamente los datos.', 'error')
            return redirect(url_for('nuevo_envase'))
        if Envase.query.filter_by(nombre=nombre).first():
            flash('Ese tipo de envase ya existe.', 'error')
            return redirect(url_for('nuevo_envase'))
        db.session.add(Envase(nombre=nombre, peso_vacio=peso))
        db.session.commit()
        flash('Envase guardado.', 'success')
        return redirect(url_for('envases'))
    return render_template('envase_form.html', envase=None)

@app.route('/envases/<int:id>/editar', methods=['GET', 'POST'])
@roles_requeridos('bascula', 'general')
def editar_envase(id):
    e = db.session.get(Envase, id)
    if not e: abort(404)
    if request.method == 'POST':
        try:
            e.peso_vacio = float(request.form['peso_vacio'].replace(',', '.'))
        except ValueError:
            flash('Peso inválido.', 'error')
            return redirect(url_for('editar_envase', id=id))
        e.nombre = request.form['nombre'].strip()
        e.activo = 'activo' in request.form
        db.session.commit()
        flash('Envase actualizado.', 'success')
        return redirect(url_for('envases'))
    return render_template('envase_form.html', envase=e)

# -------- CALIDAD --------
CALIDAD = ['Excelente', 'Buena', 'Regular', 'Mala']
PUNTOS = {
    'Excelente': 100, 'Buena': 85, 'Regular': 65, 'Mala': 30, 'Rechazo': 30,
    'Grande': 100, 'Chico': 60, 'Pulpa': 40,
    'Sí': 40, 'No': 100
}

def opciones_para_criterio(criterio):
    c_lower = criterio.lower()
    if 'tamaño' in c_lower or 'calibre' in c_lower:
        return ['Grande', 'Chico', 'Pulpa']
    elif 'granizo' in c_lower or 'daño' in c_lower or 'golpe' in c_lower or 'picadura' in c_lower:
        return ['Sí', 'No']
    return ['Excelente', 'Buena', 'Regular', 'Mala']

def criterios_para(fruta, variedad):
    if fruta == 'Uva': return ['Calibre', 'Color', 'Aspecto', 'Racimo', 'Granos dañados', 'Daños por granizo']
    if fruta == 'Tomate': return ['Tamaño', 'Color', 'Firmeza', 'Aspecto', 'Golpes', 'Picaduras', 'Daños']
    if fruta in ('Ciruela', 'Damasco'): return ['Tamaño', 'Color', 'Aspecto', 'Estado del carozo', 'Golpes', 'Picaduras', 'Daños por granizo']
    if fruta == 'Durazno': return ['Tamaño', 'Color', 'Aspecto', 'Firmeza', 'Golpes', 'Picaduras', 'Daños por granizo']
    if fruta == 'Pera': return ['Tamaño', 'Color', 'Aspecto', 'Firmeza', 'Golpes', 'Picaduras', 'Daños']
    return ['Tamaño', 'Color', 'Aspecto', 'Estado']

@app.route('/calidad')
@roles_requeridos('calidad', 'general')
def cola_calidad():
    ingresos = IngresoFruta.query.filter_by(estado='Pendiente de calidad').order_by(IngresoFruta.fecha.desc()).all()
    return render_template('cola_calidad.html', ingresos=ingresos)

@app.route('/control-calidad/<int:ingreso_id>', methods=['GET', 'POST'])
@roles_requeridos('calidad', 'general')
def control_calidad(ingreso_id):
    ingreso = db.session.get(IngresoFruta, ingreso_id)
    if not ingreso: abort(404)
    criterios = criterios_para(ingreso.fruta, ingreso.variedad)
    
    criterios_con_opciones = [(c, opciones_para_criterio(c)) for c in criterios]

    if request.method == 'POST':
        respuestas = {}
        for i, (c, ops) in enumerate(criterios_con_opciones):
            val = request.form.get(f'criterio_{i}', '')
            if val not in ops:
                flash(f'Tenés que seleccionar una opción válida para {c}.', 'error')
                return render_template('control_calidad.html', ingreso=ingreso, criterios_con_opciones=criterios_con_opciones, error=True)
            respuestas[c] = val

        # Clasificación automática según puntaje ponderado
        puntuacion = round(sum(PUNTOS.get(v, 70) for v in respuestas.values()) / len(respuestas))
        etiqueta = 'Excelente' if puntuacion >= 90 else 'Buena' if puntuacion >= 75 else 'Regular' if puntuacion >= 50 else 'Mala'
        ingreso.puntuacion = puntuacion
        ingreso.calidad = etiqueta
        ingreso.estado = 'Calificado'

        precio = Precio.query.filter_by(fruta=ingreso.fruta, variedad=ingreso.variedad, calidad=etiqueta).order_by(Precio.fecha.desc()).first()
        if not precio:
            precio = Precio.query.filter_by(fruta=ingreso.fruta, variedad=ingreso.variedad).order_by(Precio.fecha.desc()).first()
            
        precio_kg = precio.precio_kg if precio else 100.0
        importe = round(ingreso.kilos_netos * precio_kg, 2)
        vale = Vale(numero='V-' + datetime.now().strftime('%Y%m%d%H%M%S%f'), numero_lote=ingreso.numero_lote,
                    productor_id=ingreso.productor_id, fecha=ingreso.fecha, fruta=ingreso.fruta, variedad=ingreso.variedad,
                    kilos=ingreso.kilos_netos, calidad=etiqueta, precio_kg=precio_kg, importe=importe)
        db.session.add(vale)
        db.session.commit()

        if current_user.rol == 'calidad':
            return render_template('datos_cargados.html', titulo="Datos cargados", mensaje=f"El control de calidad del lote {ingreso.numero_lote} fue guardado correctamente. Clasificación generada: {etiqueta}.")

        return render_template('resultado_calidad_comprobante.html', ingreso=ingreso, respuestas=respuestas, vale=vale, precio_configurado=True)

    return render_template('control_calidad.html', ingreso=ingreso, criterios_con_opciones=criterios_con_opciones)

# -------- USUARIOS --------
@app.route('/usuarios')
@roles_requeridos('administrador')
def usuarios():
    return render_template('usuarios.html', usuarios=Usuario.query.order_by(Usuario.usuario).all())

@app.route('/usuarios/nuevo', methods=['GET', 'POST'])
@roles_requeridos('administrador')
def nuevo_usuario():
    if request.method == 'POST':
        usuario = request.form['usuario'].strip()
        nombre = request.form.get('nombre', '').strip()
        rol = request.form['rol']
        password = request.form['password']
        if rol not in ROLES or not usuario or len(password) < 6:
            flash('Completá usuario, rol y una contraseña de al menos 6 caracteres.', 'error')
            return redirect(url_for('nuevo_usuario'))
        if Usuario.query.filter_by(usuario=usuario).first():
            flash('Ese usuario ya existe.', 'error')
            return redirect(url_for('nuevo_usuario'))
        db.session.add(Usuario(usuario=usuario, nombre=nombre, rol=rol, password=generate_password_hash(password), activo=True))
        db.session.commit()
        flash('Usuario creado correctamente.', 'success')
        return redirect(url_for('usuarios'))
    return render_template('usuario_form.html', usuario=None)

@app.route('/usuarios/<int:id>/editar', methods=['GET', 'POST'])
@roles_requeridos('administrador')
def editar_usuario(id):
    u = db.session.get(Usuario, id)
    if not u: abort(404)
    if request.method == 'POST':
        u.nombre = request.form.get('nombre', '').strip()
        u.rol = request.form['rol']
        u.activo = 'activo' in request.form
        if request.form.get('password'): u.password = generate_password_hash(request.form['password'])
        db.session.commit()
        flash('Usuario actualizado.', 'success')
        return redirect(url_for('usuarios'))
    return render_template('usuario_form.html', usuario=u)

# -------- PRODUCTORES --------
@app.route('/productores')
@roles_requeridos('general', 'bascula')
def productores():
    return render_template('productores.html', productores=Productor.query.order_by(Productor.apellido, Productor.nombre).all())

@app.route('/productores/nuevo', methods=['GET', 'POST'])
@roles_requeridos('general', 'bascula')
def nuevo_productor():
    if request.method == 'POST':
        try:
            nombre, apellido, dni, telefono, email, localidad = validar_productor_form(request.form)
        except ValueError as e:
            flash(str(e), 'error')
            return render_template('productor_form.html', productor=None)
        db.session.add(Productor(nombre=nombre, apellido=apellido, dni=dni, telefono=telefono, email=email, localidad=localidad))
        db.session.commit()
        flash('Productor creado.', 'success')
        return redirect(url_for('productores'))
    return render_template('productor_form.html', productor=None)

@app.route('/productores/<int:id>/editar', methods=['GET', 'POST'])
@roles_requeridos('general', 'bascula')
def editar_productor(id):
    p = db.session.get(Productor, id)
    if not p: abort(404)
    if request.method == 'POST':
        try:
            nombre, apellido, dni, telefono, email, localidad = validar_productor_form(request.form, p)
        except ValueError as e:
            flash(str(e), 'error')
            return render_template('productor_form.html', productor=p)
        p.nombre, p.apellido, p.dni, p.telefono, p.email, p.localidad = nombre, apellido, dni, telefono, email, localidad
        p.activo = 'activo' in request.form
        db.session.commit()
        flash('Productor actualizado.', 'success')
        return redirect(url_for('detalle_productor', id=id))
    return render_template('productor_form.html', productor=p)

@app.route('/productores/<int:id>')
@roles_requeridos('general', 'bascula')
def detalle_productor(id):
    p = db.session.get(Productor, id)
    if not p: abort(404)
    return render_template('productor_detalle.html', productor=p,
                           vales=Vale.query.filter_by(productor_id=id).order_by(Vale.fecha.desc()).all(),
                           liquidaciones=Liquidacion.query.filter_by(productor_id=id).order_by(Liquidacion.fecha.desc()).all())

# -------- PRECIOS --------
@app.route('/precios')
@roles_requeridos('precios', 'general')
def precios():
    return render_template('precios.html', precios=Precio.query.order_by(Precio.fruta, Precio.variedad, Precio.calidad).all())

@app.route('/precios/nuevo', methods=['GET', 'POST'])
@roles_requeridos('precios', 'general')
def nuevo_precio():
    if request.method == 'POST':
        try:
            valor = float(request.form['precio_kg'].replace(',', '.'))
        except ValueError:
            flash('Precio inválido.', 'error')
            return redirect(url_for('nuevo_precio'))
        fruta = request.form['fruta']
        variedad = request.form['variedad']
        calidad = request.form['calidad']
        if valor <= 0 or fruta not in VARIEDADES or variedad not in VARIEDADES[fruta] or calidad not in CALIDAD:
            flash('Datos de precio inválidos. El precio debe ser mayor a cero.', 'error')
            return redirect(url_for('nuevo_precio'))
        existente = Precio.query.filter_by(fruta=fruta, variedad=variedad, calidad=calidad).order_by(Precio.fecha.desc()).first()
        if existente:
            existente.precio_kg = valor
            existente.fecha = datetime.utcnow()
        else:
            db.session.add(Precio(fruta=fruta, variedad=variedad, calidad=calidad, precio_kg=valor))
        db.session.commit()
        flash('Precio registrado/actualizado.', 'success')
        return redirect(url_for('precios'))
    return render_template('precio_form.html', precio=None)

@app.route('/precios/<int:id>/editar', methods=['GET', 'POST'])
@roles_requeridos('precios', 'general')
def editar_precio(id):
    p = db.session.get(Precio, id)
    if not p: abort(404)
    if request.method == 'POST':
        try:
            valor = float(request.form['precio_kg'].replace(',', '.'))
        except ValueError:
            flash('Precio inválido.', 'error')
            return redirect(url_for('editar_precio', id=id))
        fruta = request.form.get('fruta', '')
        variedad = request.form.get('variedad', '')
        calidad = request.form.get('calidad', '')
        if valor <= 0 or fruta not in VARIEDADES or variedad not in VARIEDADES[fruta] or calidad not in CALIDAD:
            flash('Datos de precio inválidos.', 'error')
            return redirect(url_for('editar_precio', id=id))
        p.fruta, p.variedad, p.calidad, p.precio_kg, p.fecha = fruta, variedad, calidad, valor, datetime.utcnow()
        db.session.commit()
        flash('Precio actualizado.', 'success')
        return redirect(url_for('precios'))
    return render_template('precio_form.html', precio=p)

# -------- VALES --------
@app.route('/vales')
@roles_requeridos('general', 'bascula', 'liquidaciones')
def vales():
    return render_template('vales.html', vales=Vale.query.order_by(Vale.fecha.desc()).all())

@app.route('/vales/<int:id>/anular')
@roles_requeridos('general', 'liquidaciones')
def anular_vale(id):
    v = db.session.get(Vale, id)
    if not v: abort(404)
    if v.estado != 'Pendiente':
        flash('Solo se pueden anular vales pendientes.', 'error')
    else:
        v.estado = 'Anulado'
        db.session.commit()
        flash('Vale anulado.', 'success')
    return redirect(url_for('vales'))

# -------- LIQUIDACIONES --------
@app.route('/liquidaciones')
@roles_requeridos('liquidaciones', 'general')
def liquidaciones():
    registros = Liquidacion.query.order_by(Liquidacion.fecha.desc()).all()
    deudas = {}
    for liquidacion in registros:
        if liquidacion.saldo_pendiente > 0:
            deudas[liquidacion.productor_id] = round(deudas.get(liquidacion.productor_id, 0) + liquidacion.saldo_pendiente, 2)
    productores_deudores = Productor.query.filter(Productor.id.in_(deudas)).order_by(Productor.apellido, Productor.nombre).all()
    resumen_deudas = [{'productor': productor, 'saldo': deudas[productor.id]} for productor in productores_deudores]
    return render_template('liquidaciones.html', liquidaciones=registros,
                           productores=Productor.query.filter_by(activo=True).all(), deudas_productor=resumen_deudas)

@app.route('/liquidaciones/nueva/<int:productor_id>', methods=['GET', 'POST'])
@roles_requeridos('liquidaciones', 'general')
def nueva_liquidacion(productor_id):
    p = db.session.get(Productor, productor_id)
    if not p: abort(404)
    vales = Vale.query.filter_by(productor_id=productor_id, estado='Pendiente').order_by(Vale.fecha).all()
    if not vales:
        flash('El productor no tiene vales pendientes.', 'error')
        return redirect(url_for('liquidaciones'))
    if request.method == 'POST':
        ids = []
        for raw in request.form.getlist('vale_ids'):
            try:
                ids.append(int(raw))
            except ValueError:
                pass
        seleccionados = [v for v in vales if v.id in ids]
        if not seleccionados:
            flash('Seleccioná al menos un vale para liquidar.', 'error')
            return render_template('liquidacion_nueva_pagos.html', productor=p, vales=vales, seleccionados_ids=ids, subtotal=0)
        try:
            porcentaje_bonificacion = parse_nonnegative_float(request.form.get('porcentaje_bonificacion', '0'), 'La bonificación')
            porcentaje_descuento = parse_nonnegative_float(request.form.get('porcentaje_descuento', '0'), 'El descuento')
            a = parse_nonnegative_float(request.form.get('adelanto', '0'), 'El adelanto')
        except ValueError as e:
            flash(str(e), 'error')
            return render_template('liquidacion_nueva_pagos.html', productor=p, vales=vales, seleccionados_ids=ids, subtotal=sum(v.importe for v in seleccionados))
        if porcentaje_bonificacion > 100 or porcentaje_descuento > 100:
            flash('La bonificación y el descuento deben estar entre 0 y 100%.', 'error')
            return render_template('liquidacion_nueva_pagos.html', productor=p, vales=vales, seleccionados_ids=ids, subtotal=sum(v.importe for v in seleccionados), porcentaje_bonificacion=porcentaje_bonificacion, porcentaje_descuento=porcentaje_descuento)
        subtotal = round(sum(v.importe for v in seleccionados), 2)
        b = round(subtotal * porcentaje_bonificacion / 100, 2)
        d = round(subtotal * porcentaje_descuento / 100, 2)
        monto_total = round(subtotal + b - d, 2)
        if monto_total < 0:
            flash('El descuento no puede superar el total de los vales.', 'error')
            return render_template('liquidacion_nueva_pagos.html', productor=p, vales=vales, seleccionados_ids=ids, subtotal=subtotal)
        if a > monto_total:
            flash('El adelanto no puede superar el total de la liquidación.', 'error')
            return render_template('liquidacion_nueva_pagos.html', productor=p, vales=vales, seleccionados_ids=ids, subtotal=subtotal, porcentaje_bonificacion=porcentaje_bonificacion, porcentaje_descuento=porcentaje_descuento)
        saldo_inicial = round(monto_total - a, 2)
        estado = 'Pagada' if saldo_inicial == 0 else ('Parcial' if a > 0 else 'Pendiente')
        l = Liquidacion(productor_id=productor_id, subtotal=subtotal, bonificacion=b, descuento=d,
                        porcentaje_bonificacion=porcentaje_bonificacion, porcentaje_descuento=porcentaje_descuento,
                        adelanto=a, total=saldo_inicial, monto_total=monto_total, estado=estado)
        db.session.add(l)
        db.session.flush()
        if a > 0:
            registrar_pago(l, a, 'Adelanto', fecha=l.fecha)
        for v in seleccionados:
            v.estado = 'Liquidado' if saldo_inicial == 0 else 'En liquidación'
            v.liquidacion_id = l.id
        db.session.commit()
        flash('Liquidación generada.', 'success')
        return redirect(url_for('detalle_liquidacion', id=l.id))
    return render_template('liquidacion_nueva_pagos.html', productor=p, vales=vales, seleccionados_ids=[], subtotal=0, porcentaje_bonificacion=0, porcentaje_descuento=0)

@app.route('/liquidaciones/<int:id>')
@roles_requeridos('liquidaciones', 'general')
def detalle_liquidacion(id):
    l = db.session.get(Liquidacion, id)
    if not l: abort(404)
    return render_template('liquidacion.html', liquidacion=l)

@app.route('/liquidaciones/<int:id>/pagar', methods=['POST'])
@roles_requeridos('liquidaciones', 'general')
def pagar_liquidacion(id):
    l = db.session.get(Liquidacion, id)
    if not l: abort(404)
    saldo = l.saldo_pendiente
    if saldo <= 0:
        flash('Esta liquidación ya está pagada.', 'error')
        return redirect(url_for('detalle_liquidacion', id=id))
    try:
        importe = round(parse_nonnegative_float(request.form.get('monto', str(saldo)), 'El pago'), 2)
    except ValueError as e:
        flash(str(e), 'error')
        return redirect(url_for('detalle_liquidacion', id=id))
    if importe <= 0 or importe > saldo:
        flash('El pago debe ser mayor a cero y no superar el saldo pendiente.', 'error')
        return redirect(url_for('detalle_liquidacion', id=id))
    registrar_pago(l, importe, 'Pago')
    l.estado = 'Pagada' if l.saldo_pendiente == 0 else 'Parcial'
    for vale in l.vales:
        vale.estado = 'Liquidado' if l.estado == 'Pagada' else 'En liquidación'
    db.session.commit()
    flash('Pago registrado.', 'success')
    return redirect(url_for('detalle_liquidacion', id=id))

@app.route('/liquidaciones/productor/<int:productor_id>/pagar', methods=['POST'])
@roles_requeridos('liquidaciones', 'general')
def pagar_deuda_productor(productor_id):
    productor = db.session.get(Productor, productor_id)
    if not productor: abort(404)
    abiertas = Liquidacion.query.filter(Liquidacion.productor_id == productor_id, Liquidacion.estado != 'Pagada').order_by(Liquidacion.fecha, Liquidacion.id).all()
    saldo_total = round(sum(liquidacion.saldo_pendiente for liquidacion in abiertas), 2)
    try:
        importe = round(parse_nonnegative_float(request.form.get('monto', str(saldo_total)), 'El pago'), 2)
    except ValueError as e:
        flash(str(e), 'error')
        return redirect(url_for('liquidaciones'))
    if importe <= 0 or importe > saldo_total:
        flash('El pago debe ser mayor a cero y no superar la deuda total del productor.', 'error')
        return redirect(url_for('liquidaciones'))
    restante = importe
    for liquidacion in abiertas:
        saldo = liquidacion.saldo_pendiente
        pago = min(restante, saldo)
        if pago <= 0:
            continue
        registrar_pago(liquidacion, pago, 'Pago global')
        saldo_nuevo = round(saldo - pago, 2)
        liquidacion.estado = 'Pagada' if saldo_nuevo == 0 else 'Parcial'
        for vale in liquidacion.vales:
            vale.estado = 'Liquidado' if saldo_nuevo == 0 else 'En liquidación'
        restante = round(restante - pago, 2)
        if restante <= 0:
            break
    db.session.commit()
    flash('Pago aplicado a la deuda del productor, comenzando por las liquidaciones más antiguas.', 'success')
    return redirect(url_for('liquidaciones'))

@app.route('/informes')
@login_required
def informes():
    vales = Vale.query.filter(Vale.estado != 'Anulado').all()
    total = sum(v.kilos for v in vales)
    por = {}
    for v in vales: por[v.fruta] = por.get(v.fruta, 0) + v.kilos
    total2 = sum(por.values()) or 1
    frutas = [{'nombre': k, 'kilos': v, 'porcentaje': round(v / total2 * 100, 1)} for k, v in por.items()]
    frutas.sort(key=lambda x: x['kilos'], reverse=True)
    return render_template('informes.html', total_kilos=total,
                           total_liquidado=sum(l.monto_pagado for l in Liquidacion.query.all()),
                           productores_activos=Productor.query.filter_by(activo=True).count(), frutas=frutas)

def _dibujar_logo(pdf, w, h):
    logo_path = os.path.join(app.root_path, 'static', 'logo_trador.png')
    if os.path.exists(logo_path):
        # Dibujamos el logo oficial de Trador S.A.
        pdf.drawImage(logo_path, 35, h - 80, width=220, height=55, mask='auto', preserveAspectRatio=True)
    else:
        pdf.setStrokeColor(colors.HexColor('#171c63'))
        pdf.setFillColor(colors.HexColor('#f8f9fc'))
        pdf.roundRect(35, h - 85, 230, 60, 6, fill=1, stroke=1)
        pdf.setFillColor(colors.HexColor('#171c63'))
        pdf.setFont('Helvetica-Bold', 20)
        pdf.drawString(48, h - 50, 'TRADOR S.A.')

@app.route('/vales/<int:id>/pdf')
@roles_requeridos('general', 'bascula', 'liquidaciones')
def pdf_vale(id):
    v = db.session.get(Vale, id)
    if not v: abort(404)
    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    
    # Encabezado con Logo Trador S.A.
    _dibujar_logo(pdf, w, h)
    
    # Cuadro Remito N° / Fecha
    pdf.setStrokeColor(colors.HexColor('#171c63'))
    pdf.setFillColor(colors.HexColor('#ffffff'))
    pdf.roundRect(380, h - 85, 180, 60, 6, fill=1, stroke=1)
    
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.setFont('Helvetica-Bold', 12)
    pdf.drawString(390, h - 45, 'REMITO / VALE')
    pdf.setFont('Helvetica-Bold', 10)
    pdf.drawString(390, h - 60, f'N°: {v.numero}')
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.drawString(390, h - 75, f'FECHA: {hora_local_argentina(v.fecha).strftime("%d/%m/%Y %H:%M")}')

    # Cuadro Productor
    y = h - 110
    pdf.setStrokeColor(colors.HexColor('#cccccc'))
    pdf.setFillColor(colors.HexColor('#ffffff'))
    pdf.roundRect(35, y - 65, 525, 60, 4, fill=1, stroke=1)
    
    pdf.setFont('Helvetica-Bold', 9)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.drawString(45, y - 20, 'PRODUCTOR:')
    pdf.drawString(45, y - 35, 'DNI / CUIT:')
    pdf.drawString(45, y - 50, 'LOCALIDAD:')
    
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#000000'))
    pdf.drawString(120, y - 20, f'{v.productor.apellido}, {v.productor.nombre}')
    pdf.drawString(120, y - 35, f'{v.productor.dni}')
    pdf.drawString(120, y - 50, f'{v.productor.localidad or "-"}')

    pdf.setFont('Helvetica-Bold', 9)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.drawString(330, y - 20, 'LOTE N°:')
    pdf.drawString(330, y - 35, 'TELÉFONO:')
    
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#000000'))
    pdf.drawString(400, y - 20, f'{v.numero_lote}')
    pdf.drawString(400, y - 35, f'{v.productor.telefono or "-"}')

    # Tabla de Detalle
    y = y - 90
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.rect(35, y, 525, 20, fill=1, stroke=0)
    pdf.setFillColor(colors.white)
    pdf.setFont('Helvetica-Bold', 9)
    pdf.drawString(45, y + 6, 'ARTÍCULO / FRUTA')
    pdf.drawString(200, y + 6, 'DESCRIPCIÓN / VARIEDAD')
    pdf.drawString(350, y + 6, 'CALIDAD')
    pdf.drawRightString(550, y + 6, 'CANTIDAD (KG)')

    y -= 25
    pdf.setFillColor(colors.black)
    pdf.setFont('Helvetica', 9)
    pdf.drawString(45, y, f'{v.fruta}')
    pdf.drawString(200, y, f'{v.variedad}')
    pdf.drawString(350, y, f'{v.calidad}')
    pdf.drawRightString(550, y, f'{v.kilos:,.2f} kg')

    # Línea de separación
    y -= 15
    pdf.setStrokeColor(colors.HexColor('#e0e0e0'))
    pdf.line(35, y, 560, y)

    y -= 80
    pdf.setStrokeColor(colors.black)
    pdf.line(350, y, 530, y)
    pdf.setFont('Helvetica-Bold', 8)
    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.drawCentredString(440, y - 12, 'FIRMA Y SELLO DE CONFORMIDAD')

    pdf.save()
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f'vale_{v.numero_lote}.pdf', mimetype='application/pdf')

@app.route('/liquidaciones/<int:id>/pdf')
@roles_requeridos('liquidaciones', 'general')
def pdf_liquidacion(id):
    l = db.session.get(Liquidacion, id)
    if not l: abort(404)
    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    
    # Encabezado con Logo Trador S.A.
    _dibujar_logo(pdf, w, h)
    
    # Cuadro Liquidación N° / Fecha
    pdf.setStrokeColor(colors.HexColor('#171c63'))
    pdf.setFillColor(colors.HexColor('#ffffff'))
    pdf.roundRect(380, h - 85, 180, 60, 6, fill=1, stroke=1)
    
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.setFont('Helvetica-Bold', 12)
    pdf.drawString(390, h - 45, 'LIQUIDACIÓN')
    pdf.setFont('Helvetica-Bold', 10)
    pdf.drawString(390, h - 60, f'N°: LIQ-{l.id:06d}')
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.drawString(390, h - 75, f'FECHA: {l.fecha.strftime("%d/%m/%Y")}')

    # Cuadro Productor
    y = h - 110
    pdf.setStrokeColor(colors.HexColor('#cccccc'))
    pdf.setFillColor(colors.HexColor('#ffffff'))
    pdf.roundRect(35, y - 65, 525, 60, 4, fill=1, stroke=1)
    
    pdf.setFont('Helvetica-Bold', 9)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.drawString(45, y - 20, 'PRODUCTOR:')
    pdf.drawString(45, y - 35, 'DNI / CUIT:')
    pdf.drawString(45, y - 50, 'LOCALIDAD:')
    
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#000000'))
    pdf.drawString(120, y - 20, f'{l.productor.apellido}, {l.productor.nombre}')
    pdf.drawString(120, y - 35, f'{l.productor.dni}')
    pdf.drawString(120, y - 50, f'{l.productor.localidad or "-"}')

    pdf.setFont('Helvetica-Bold', 9)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.drawString(330, y - 20, 'ESTADO:')
    pdf.drawString(330, y - 35, 'TELÉFONO:')
    
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#000000'))
    pdf.drawString(400, y - 20, f'{l.estado}')
    pdf.drawString(400, y - 35, f'{l.productor.telefono or "-"}')

    # Tabla de Vales liquidados
    y = y - 90
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.rect(35, y, 525, 20, fill=1, stroke=0)
    pdf.setFillColor(colors.white)
    pdf.setFont('Helvetica-Bold', 8)
    pdf.drawString(40, y + 6, 'VALE')
    pdf.drawString(125, y + 6, 'LOTE')
    pdf.drawString(210, y + 6, 'FRUTA / VARIEDAD')
    pdf.drawString(315, y + 6, 'CALIDAD')
    pdf.drawRightString(410, y + 6, 'KILOS')
    pdf.drawRightString(475, y + 6, '$/KG')
    pdf.drawRightString(550, y + 6, 'IMPORTE')

    y -= 18
    pdf.setFillColor(colors.black)
    pdf.setFont('Helvetica', 7)
    
    for v in l.vales:
        columnas = [
            (40, 80, ajustar_texto_pdf(v.numero, 80, 'Helvetica', 7)),
            (125, 80, ajustar_texto_pdf(v.numero_lote, 80, 'Helvetica', 7)),
            (210, 100, ajustar_texto_pdf(f'{v.fruta} - {v.variedad}', 100, 'Helvetica', 7)),
            (315, 55, ajustar_texto_pdf(v.calidad, 55, 'Helvetica', 7)),
        ]
        alto_fila = max(len(lineas) for _, _, lineas in columnas)
        for indice_linea in range(alto_fila):
            posicion_y = y - indice_linea * 9
            for posicion_x, _, lineas in columnas:
                if indice_linea < len(lineas):
                    pdf.drawString(posicion_x, posicion_y, lineas[indice_linea])
        pdf.drawRightString(410, y, f'{v.kilos:,.2f}')
        pdf.drawRightString(475, y, f'${v.precio_kg:,.2f}')
        pdf.drawRightString(550, y, f'${v.importe:,.2f}')
        y -= alto_fila * 9 + 4

    # Línea de separación
    y -= 5
    pdf.setStrokeColor(colors.HexColor('#e0e0e0'))
    pdf.line(35, y, 560, y)

    # Totales y Desglose
    y -= 20
    pdf.setFont('Helvetica', 9)
    pdf.drawString(350, y, 'Subtotal Vales:')
    pdf.drawRightString(550, y, f'${l.subtotal:,.2f}')
    
    if l.bonificacion > 0:
        y -= 15
        pdf.drawString(350, y, f'Bonificación ({l.porcentaje_bonificacion:g}%):')
        pdf.drawRightString(550, y, f'+${l.bonificacion:,.2f}')
        
    if l.descuento > 0:
        y -= 15
        pdf.drawString(350, y, f'Descuento ({l.porcentaje_descuento:g}%):')
        pdf.drawRightString(550, y, f'-${l.descuento:,.2f}')
    y -= 22
    pdf.setFont('Helvetica-Bold', 11)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.drawString(350, y, 'TOTAL LIQUIDACIÓN:')
    pdf.drawRightString(550, y, f'${l.monto_total:,.2f}')

    y -= 18
    pdf.setFont('Helvetica', 9)
    pdf.drawString(350, y, 'Pagado a la fecha:')
    pdf.drawRightString(550, y, f'${l.monto_pagado:,.2f}')
    y -= 15
    pdf.setFont('Helvetica-Bold', 10)
    pdf.drawString(350, y, 'SALDO PENDIENTE:')
    pdf.drawRightString(550, y, f'${l.saldo_pendiente:,.2f}')

    # Firma
    y -= 60
    pdf.setStrokeColor(colors.black)
    pdf.line(350, y, 530, y)
    pdf.setFont('Helvetica-Bold', 8)
    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.drawCentredString(440, y - 12, 'FIRMA Y SELLO DE RECEPCIÓN')

    pdf.save()
    buf.seek(0)
    return send_file(buf, as_attachment=False, download_name=f'liquidacion_{id}.pdf', mimetype='application/pdf')

@app.route('/pagos/<int:pago_id>/recibo.pdf')
@roles_requeridos('liquidaciones', 'general')
def pdf_recibo_pago(pago_id):
    pago = db.session.get(PagoLiquidacion, pago_id)
    if not pago: abort(404)
    liquidacion = pago.liquidacion
    productor = liquidacion.productor
    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _dibujar_logo(pdf, w, h)

    pdf.setStrokeColor(colors.HexColor('#171c63'))
    pdf.setFillColor(colors.white)
    pdf.roundRect(365, h - 88, 195, 64, 6, fill=1, stroke=1)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.setFont('Helvetica-Bold', 13)
    pdf.drawString(378, h - 48, 'RECIBO DE PAGO')
    pdf.setFont('Helvetica-Bold', 10)
    pdf.drawString(378, h - 64, f'N°: {pago.numero_recibo}')
    pdf.setFont('Helvetica', 9)
    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.drawString(378, h - 79, f'FECHA: {hora_local_argentina(pago.fecha).strftime("%d/%m/%Y %H:%M")}')

    y = h - 125
    pdf.setStrokeColor(colors.HexColor('#cccccc'))
    pdf.roundRect(35, y - 82, 525, 74, 4, fill=1, stroke=1)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.setFont('Helvetica-Bold', 9)
    pdf.drawString(48, y - 28, 'RECIBIMOS DE:')
    pdf.drawString(48, y - 47, 'DNI / CUIT:')
    pdf.drawString(48, y - 66, 'LOCALIDAD:')
    pdf.setFillColor(colors.black)
    pdf.setFont('Helvetica', 10)
    pdf.drawString(140, y - 28, f'{productor.apellido}, {productor.nombre}')
    pdf.drawString(140, y - 47, f'{productor.dni}')
    pdf.drawString(140, y - 66, f'{productor.localidad or "-"}')

    y -= 120
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.setFont('Helvetica-Bold', 10)
    pdf.drawString(45, y, f'LIQUIDACIÓN: LIQ-{liquidacion.id:06d}')
    pdf.drawString(45, y - 22, f'CONCEPTO: {pago.tipo}')
    pdf.setStrokeColor(colors.HexColor('#e0e0e0'))
    pdf.line(35, y - 42, 560, y - 42)

    pdf.setFont('Helvetica-Bold', 12)
    pdf.drawString(45, y - 78, 'IMPORTE RECIBIDO:')
    pdf.setFont('Helvetica-Bold', 20)
    pdf.setFillColor(colors.HexColor('#171c63'))
    pdf.drawRightString(550, y - 80, f'${pago.importe:,.2f}')

    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.setFont('Helvetica', 9)
    pdf.drawString(45, y - 112, f'Pago aplicado a la liquidación del productor como {pago.tipo.lower()}.')
    pdf.drawString(45, y - 128, f'Número de recibo: {pago.numero_recibo}')

    pdf.setStrokeColor(colors.black)
    pdf.line(345, y - 205, 535, y - 205)
    pdf.setFont('Helvetica-Bold', 8)
    pdf.setFillColor(colors.HexColor('#333333'))
    pdf.drawCentredString(440, y - 218, 'FIRMA Y SELLO DE CAJA')
    pdf.line(65, y - 205, 255, y - 205)
    pdf.drawCentredString(160, y - 218, 'FIRMA DEL PRODUCTOR')

    pdf.save()
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f'recibo_{pago.numero_recibo}.pdf', mimetype='application/pdf')

with app.app_context():
    db.create_all()
    pago_cols = {r[1] for r in db.session.execute(db.text('PRAGMA table_info(pago_liquidacion)')).fetchall()}
    if 'numero_recibo' not in pago_cols: db.session.execute(db.text("ALTER TABLE pago_liquidacion ADD COLUMN numero_recibo VARCHAR(40) NOT NULL DEFAULT ''"))
    for pago in PagoLiquidacion.query.filter_by(numero_recibo='').order_by(PagoLiquidacion.id).all():
        pago.numero_recibo = f'REC-{pago.fecha.year}-{pago.id:06d}'
    db.session.flush()
    db.session.execute(db.text('CREATE UNIQUE INDEX IF NOT EXISTS ix_pago_liquidacion_numero_recibo ON pago_liquidacion (numero_recibo)'))
    liquidacion_cols = {r[1] for r in db.session.execute(db.text('PRAGMA table_info(liquidacion)')).fetchall()}
    if 'porcentaje_bonificacion' not in liquidacion_cols: db.session.execute(db.text('ALTER TABLE liquidacion ADD COLUMN porcentaje_bonificacion FLOAT NOT NULL DEFAULT 0'))
    if 'porcentaje_descuento' not in liquidacion_cols: db.session.execute(db.text('ALTER TABLE liquidacion ADD COLUMN porcentaje_descuento FLOAT NOT NULL DEFAULT 0'))
    if 'monto_total' not in liquidacion_cols: db.session.execute(db.text('ALTER TABLE liquidacion ADD COLUMN monto_total FLOAT NOT NULL DEFAULT 0'))
    ingreso_cols = {r[1] for r in db.session.execute(db.text('PRAGMA table_info(ingreso_fruta)')).fetchall()}
    if 'numero_lote' not in ingreso_cols: db.session.execute(db.text("ALTER TABLE ingreso_fruta ADD COLUMN numero_lote VARCHAR(50) NOT NULL DEFAULT ''"))
    vale_cols = {r[1] for r in db.session.execute(db.text('PRAGMA table_info(vale)')).fetchall()}
    if 'numero_lote' not in vale_cols: db.session.execute(db.text("ALTER TABLE vale ADD COLUMN numero_lote VARCHAR(50) NOT NULL DEFAULT ''"))
    for row in db.session.execute(db.text("SELECT id FROM ingreso_fruta WHERE numero_lote='' ORDER BY id")).fetchall():
        db.session.execute(db.text("UPDATE ingreso_fruta SET numero_lote=:l WHERE id=:id"), {'l': f'LEG-{row[0]:06d}', 'id': row[0]})
    for row in db.session.execute(db.text("SELECT id FROM vale WHERE numero_lote='' ORDER BY id")).fetchall():
        db.session.execute(db.text("UPDATE vale SET numero_lote=:l WHERE id=:id"), {'l': f'LEG-VALE-{row[0]:06d}', 'id': row[0]})
    cols = {r[1] for r in db.session.execute(db.text('PRAGMA table_info(usuario)')).fetchall()}
    if 'rol' not in cols: db.session.execute(db.text("ALTER TABLE usuario ADD COLUMN rol VARCHAR(30) NOT NULL DEFAULT 'general'"))
    if 'nombre' not in cols: db.session.execute(db.text("ALTER TABLE usuario ADD COLUMN nombre VARCHAR(120) DEFAULT ''"))
    if 'activo' not in cols: db.session.execute(db.text("ALTER TABLE usuario ADD COLUMN activo BOOLEAN NOT NULL DEFAULT 1"))
    db.session.flush()
    for liquidacion in Liquidacion.query.all():
        if liquidacion.monto_total == 0:
            liquidacion.monto_total = round(liquidacion.total + liquidacion.adelanto, 2)
        if liquidacion.subtotal > 0 and liquidacion.porcentaje_bonificacion == 0 and liquidacion.bonificacion > 0:
            liquidacion.porcentaje_bonificacion = round(liquidacion.bonificacion / liquidacion.subtotal * 100, 2)
        if liquidacion.subtotal > 0 and liquidacion.porcentaje_descuento == 0 and liquidacion.descuento > 0:
            liquidacion.porcentaje_descuento = round(liquidacion.descuento / liquidacion.subtotal * 100, 2)
        if not liquidacion.pagos:
            if liquidacion.adelanto > 0:
                registrar_pago(liquidacion, liquidacion.adelanto, 'Adelanto', fecha=liquidacion.fecha)
            if liquidacion.estado == 'Pagada':
                saldo_historico = round(liquidacion.monto_total - liquidacion.adelanto, 2)
                if saldo_historico > 0:
                    registrar_pago(liquidacion, saldo_historico, 'Pago final', fecha=liquidacion.fecha)
                elif liquidacion.adelanto == 0 and liquidacion.monto_total > 0:
                    registrar_pago(liquidacion, liquidacion.monto_total, 'Pago', fecha=liquidacion.fecha)
        db.session.flush()
        if liquidacion.saldo_pendiente == 0:
            liquidacion.estado = 'Pagada'
        elif liquidacion.monto_pagado > 0:
            liquidacion.estado = 'Parcial'
        else:
            liquidacion.estado = 'Pendiente'
        for vale in liquidacion.vales:
            vale.estado = 'Liquidado' if liquidacion.saldo_pendiente == 0 else 'En liquidación'
    db.session.commit()
    admin = Usuario.query.filter_by(usuario='admin').first()
    if not admin:
        db.session.add(Usuario(usuario='admin', nombre='Administrador', rol='administrador', activo=True, password=generate_password_hash('admin123')))
        db.session.commit()
    elif admin.rol != 'administrador':
        admin.rol = 'administrador'
        admin.activo = True
        db.session.commit()
    if Envase.query.count() == 0:
        db.session.add_all([Envase(nombre='Cajón plástico', peso_vacio=2.5), Envase(nombre='Bin', peso_vacio=60), Envase(nombre='Pallet', peso_vacio=25)])
        db.session.commit()

if __name__ == '__main__':
    app.run(debug=True)
