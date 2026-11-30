from flask import Flask, request, jsonify, send_from_directory
from flask.helpers import make_response
from flask_mysqldb import MySQL
from flask_cors import CORS, cross_origin
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from datetime import date
import os
import uuid
import mysql.connector


def get_db_connection():
    return mysql.connector.connect(
        host=os.getenv('MYSQLHOST'),
        user=os.getenv('MYSQLUSER'),
        password=os.getenv('MYSQLPASSWORD'),
        database=os.getenv('MYSQLDATABASE'),
        port=int(os.getenv('MYSQLPORT', 3306))
    )


app = Flask(__name__)

app.config['JSON_AS_ASCII'] = False

app.config["MYSQL_HOST"] = os.environ.get("DB_HOST")
app.config["MYSQL_USER"] = os.environ.get("DB_USER")
app.config["MYSQL_PASSWORD"] = os.environ.get("DB_PASSWORD")
app.config["MYSQL_DB"] = os.environ.get("DB_NAME")
app.config["MYSQL_PORT"] = int(os.environ.get("DB_PORT", 3306))

mysql = MySQL(app)

CORS(
    app,
    resources={r"/*": {"origins": "*"}},
    allow_headers=["Content-Type", "Authorization"],
    methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"]
)


DOMINIO_INSTITUCIONAL = "@sagradoalcal.edu.ar"

# ============================================================
# CONFIGURACIÓN DE SUBIDA DE IMÁGENES (OPCIÓN 1 - UPLOADS)
# ============================================================
UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", "uploads")
EXTENSIONES_PERMITIDAS = {"png", "jpg", "jpeg", "gif", "webp"}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def extension_permitida(nombre_archivo):
    return (
        "." in nombre_archivo
        and nombre_archivo.rsplit(".", 1)[1].lower() in EXTENSIONES_PERMITIDAS
    )


@app.route("/uploads/<path:nombre_archivo>", methods=["GET"])
def servir_imagen_novedad(nombre_archivo):
    nombre_seguro = secure_filename(nombre_archivo)
    return send_from_directory(UPLOAD_FOLDER, nombre_seguro)


# ==========================================
# SESIONES DE USUARIO
# ==========================================

SECRET_KEY = os.environ.get("SECRET_KEY")


def crear_token_sesion(user_id):
    if not SECRET_KEY:
        raise RuntimeError("Falta configurar SECRET_KEY en Railway.")

    serializer = URLSafeTimedSerializer(SECRET_KEY)

    return serializer.dumps(
        {"user_id": user_id},
        salt="sesion-colegio"
    )


def obtener_usuario_del_token():
    encabezado = request.headers.get("Authorization", "")

    if not encabezado.startswith("Bearer "):
        return None

    token = encabezado.replace("Bearer ", "", 1).strip()

    if not token or not SECRET_KEY:
        return None

    try:
        serializer = URLSafeTimedSerializer(SECRET_KEY)

        datos = serializer.loads(
            token,
            salt="sesion-colegio",
            max_age=43200  # 12 horas
        )

        return datos.get("user_id")

    except (BadSignature, SignatureExpired):
        return None


def obtener_usuario_por_email(email):
    cursor = mysql.connection.cursor()

    sql = """
        SELECT
            u.id,
            u.nombre,
            u.apellido,
            u.email,
            u.contrasenia,
            u.google_email,
            r.nombre_rol
        FROM usuario u
        LEFT JOIN roles r ON u.rol_id = r.idINT
        WHERE LOWER(u.email) = LOWER(%s)
        LIMIT 1
    """

    cursor.execute(sql, (email,))
    usuario = cursor.fetchone()
    cursor.close()

    return usuario

def validar_rol(rol):
    rol = str(rol or "").strip().lower()

    equivalencias = {
        "administrador": "administrador",
        "docente": "docente",
        "preceptor": "preceptor",
        "alumno": "alumno",
        "exalumno": "ex_alumno",
        "ex-alumno": "ex_alumno",
        "ex_alumno": "ex_alumno",
        "secretaria": "secretaria",
        "secretario": "secretaria",
        "director": "conduccion",
        "coordinador": "conduccion",
        "conduccion": "conduccion",
    }

    return equivalencias.get(rol, "")


def preparar_respuesta_usuario(usuario):

    return {
        "id": usuario[0],
        "nombre": usuario[1],
        "apellido": usuario[2],
        "email": usuario[3],
        "rol": validar_rol(usuario[6])
    }


def registrar_usuario_institucional_automatico(email, nombre_google="", apellido_google="", password=""):
    """
    Crea automáticamente el perfil, usuario (rol ex_alumno) y registro en ex_alumno
    para cualquier correo válido terminado en @sagradoalcal.edu.ar que aún no exista.
    """
    cursor = mysql.connection.cursor()
    try:
        cursor.execute("""
            SELECT idINT
            FROM roles
            WHERE LOWER(REPLACE(nombre_rol, ' ', '')) IN ('exalumno', 'ex_alumno', 'ex-alumno')
            LIMIT 1
        """)
        fila_rol = cursor.fetchone()
        rol_id = int(fila_rol[0]) if fila_rol else 1

        local_part = email.split("@")[0]
        partes = [p.capitalize() for p in local_part.replace("_", ".").split(".") if p]
        nombre = (nombre_google or (partes[0] if len(partes) > 0 else "Usuario")).strip()
        apellido = (apellido_google or (" ".join(partes[1:]) if len(partes) > 1 else "Institucional")).strip()

        cursor.execute("""
            INSERT INTO perfil (es_exalumno, orientacion)
            VALUES (1, NULL)
        """)
        perfil_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO usuario (nombre, apellido, email, contrasenia, google_email, rol_id, perfil_idperfil)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (nombre, apellido, email, password or "", email, rol_id, perfil_id))

        cursor.execute("""
            INSERT INTO ex_alumno (perfil_idperfil)
            VALUES (%s)
        """, (perfil_id,))

        mysql.connection.commit()
    except Exception as e:
        mysql.connection.rollback()
        print("ERROR AUTO-REGISTRANDO USUARIO:", str(e), flush=True)
        raise
    finally:
        cursor.close()

    return obtener_usuario_por_email(email)

#####################################################################################

#PROYECTO

@app.route("/nuevo_usuario", methods=["POST"])
@cross_origin()
def insertar_usuario():
    nombre = request.json["nombre"]
    apellido = request.json["apellido"]
    provincia = request.json["provincia"]

    cursor = mysql.connection.cursor()

    sql = "INSERT INTO Usuarios(nombre, apellido, provincia) values(%s, %s, %s);"
    cursor.execute(sql, (nombre, apellido, provincia))

    mysql.connection.commit()

    cursor.close()
    response = make_response()

    response = jsonify({"resultado":"Agregado nuevo usuario"})
    return response


@app.route("/traer_usuarios", methods=["GET"])
@cross_origin()
def listar_jugadores():
    sql = "SELECT idUsuarios, nombre, apellido, provincia FROM Usuarios"

    cursor = mysql.connection.cursor()
    cursor.execute(sql)

    resultado = cursor.fetchall()

    cursor.close()
    response = make_response()

    if resultado is None:
        response = jsonify({"mensaje":None})
        return response
    else:
        usuarios = []

        for i in resultado:
            p = {"id":i[0], "nombre":i[1], "apellido":i[2], "provincia":i[3]}
            usuarios.append(p)

        return jsonify(usuarios)


@cross_origin
@app.route("/eliminar_usuario/<id>", methods=["DELETE"])
def eliminar_usuario(id):

    sql = "DELETE FROM Usuarios WHERE idUsuarios=%s"

    cursor = mysql.connection.cursor()
    cursor.execute(sql, (id,))

    mysql.connection.commit()

    cursor.close()
    response = make_response()

    response = jsonify({"resultado":"Usuario eliminado"})
    return response


@cross_origin
@app.route("/actualizar_usuario/<id>", methods=["PUT"])
def actualizar_usuario(id):
    nombre = request.json["nom"]

    sql = "UPDATE Usuarios SET nombre=%s WHERE idUsuarios=%s"

    cursor = mysql.connection.cursor()
    cursor.execute(sql, (nombre, id))
    mysql.connection.commit()

    cursor.close()
    response = make_response()

    response = jsonify({"resultado":"Usuario no activo"})
    return response


#########################################################################

# Proyecto

# ================================
# SECCIÓN: REGISTRO DE ASISTENCIA

@app.route("/modalidad", methods=["POST"])
@cross_origin()
def insertar_modalidad():
    try:
        datos = request.get_json(force=True)
        nombre_modalidad = datos["nombre_modalidad"]

        cursor = mysql.connection.cursor()
        sql = "INSERT INTO Modalidad(nombre_modalidad) VALUES (%s);"
        cursor.execute(sql, (nombre_modalidad,))
        mysql.connection.commit()
        cursor.close()

        return jsonify({"resultado": "Modalidad agregada correctamente"}), 201
    except Exception as e:
        return jsonify({"error": f"Error al guardar modalidad: {str(e)}"}), 500


@app.route("/nueva_asistencia", methods=["POST"])
@cross_origin()
def insertar_asistencia():

    try:
        datos = request.get_json(force=True)
        fecha = datos.get("fecha")
        legajo_alumno = datos.get("id_alumno")
        tipo_asistencia = datos.get("opcionSeleccionada")

        cursor = mysql.connection.cursor()
        sql0= "Select idAlumno from alumno where legajo = %s"
        cursor.execute(sql0, (legajo_alumno,))
        resultado = cursor.fetchone()
        id_alumno = resultado[0]

        print("fecha: ", fecha, flush=True)
        print("legajo: ", legajo_alumno, flush=True)
        print("tipo: ", tipo_asistencia, flush=True)
        print("idalumno: ", id_alumno, flush=True)

        RUTA_VOLUME = "/data"
        NOMBRE_ARCHIVO = "debug_asistencia.txt"
        ruta_completa = os.path.join(RUTA_VOLUME, NOMBRE_ARCHIVO)

        os.makedirs(RUTA_VOLUME, exist_ok=True)

        texto = (
            f"Fecha: {fecha}, "
            f"Datos recibidos: {datos}, "
            f"Legajo: {legajo_alumno}, "
            f"Legajo limpio: {id_alumno}, "
            f"tipo asistencia: {tipo_asistencia}\n"
        )

        with open(ruta_completa, "a", encoding="utf-8") as f:
            f.write(texto)

        sql = "INSERT INTO asistencia(fecha, Alumno_idAlumno, tipo_asistencia_idtipo_asistencia) VALUES (%s, %s, %s)"
        cursor.execute(sql, (fecha, id_alumno, tipo_asistencia))
        mysql.connection.commit()
        cursor.close()

        return jsonify({"resultado": "Asistencia registrada correctamente"}), 201
    except Exception as e:
        return jsonify({"error": f"Error en el registro de asistencia: {str(e)}"}), 500


@app.route("/traer_asistencias", methods=["GET"])
@cross_origin()
def listar_asistencias():
    try:
        sql = "SELECT idasistencia, fecha, estado, preceptor_idpreceptor, Alumno_idAlumno FROM Asistencia"
        cursor = mysql.connection.cursor()
        cursor.execute(sql)
        resultado = cursor.fetchall()
        cursor.close()

        if not resultado:
            return jsonify([])

        asistencias = []
        for i in resultado:
            fecha_str = i[1].strftime('%Y-%m-%d %H:%M:%S') if hasattr(i[1], 'strftime') else str(i[1])
            asistencias.append({
                "id_asistencia": i[0],
                "fecha": fecha_str,
                "estado": i[2],
                "id_preceptor": i[3],
                "id_alumno": i[4]
            })

        return jsonify(asistencias), 200
    except Exception as e:
        return jsonify({"error": f"Error al listar: {str(e)}"}), 500

# ==============================================================================
# SECCIÓN: ESTADÍSTICAS Y GRÁFICOS POR ALUMNO
# ==============================================================================

@app.route("/traer_alumnos", methods=["GET"])
@cross_origin()
def traer_alumnos():
    try:
        cursor = mysql.connection.cursor()
        cursor.execute("SELECT * FROM alumno")
        columnas = [desc[0] for desc in cursor.description]
        filas = cursor.fetchall()
        cursor.close()

        alumnos = [dict(zip(columnas, fila)) for fila in filas]
        return jsonify(alumnos), 200
    except Exception as e:
        return jsonify({"error": f"Error al traer alumnos: {str(e)}"}), 500


@app.route("/estadisticas_alumno/<int:id_alumno>", methods=["GET"])
@cross_origin()
def estadisticas_alumno(id_alumno):
    try:
        cursor = mysql.connection.cursor()
        sql = """
            SELECT a.tipo_asistencia_idtipo_asistencia, t.*
            FROM asistencia a
            LEFT JOIN tipo_asistencia t 
                ON a.tipo_asistencia_idtipo_asistencia = t.idtipo_asistencia
            WHERE a.Alumno_idAlumno = %s
        """
        cursor.execute(sql, (id_alumno,))
        columnas = [desc[0] for desc in cursor.description]
        filas = cursor.fetchall()
        cursor.close()

        total_registros = len(filas)
        if total_registros == 0:
            return jsonify({
                "entradas_registradas": 0,
                "llegadas_tarde": 0,
                "porcentaje_asistencia": 0,
                "porcentaje_inasistencia": 0
            }), 200

        presentes = 0
        tardes = 0

        for fila in filas:
            registro = dict(zip(columnas, fila))
            texto_fila = " ".join(str(v).lower() for v in registro.values() if v is not None)
            id_tipo = registro.get("tipo_asistencia_idtipo_asistencia")

            if "tarde" in texto_fila or id_tipo == 2:
                tardes += 1
            elif "presente" in texto_fila or id_tipo == 1:
                presentes += 1

        entradas_registradas = presentes + tardes
        porcentaje_asistencia = round((entradas_registradas / total_registros) * 100)
        porcentaje_inasistencia = 100 - porcentaje_asistencia

        return jsonify({
            "entradas_registradas": entradas_registradas,
            "llegadas_tarde": tardes,
            "porcentaje_asistencia": porcentaje_asistencia,
            "porcentaje_inasistencia": porcentaje_inasistencia
        }), 200

    except Exception as e:
        return jsonify({"error": f"Error al calcular estadísticas: {str(e)}"}), 500


@app.route("/traer_cursos", methods=["GET"])
@cross_origin()
def traer_cursos():
    try:
        cursor = mysql.connection.cursor()
        cursor.execute("SELECT * FROM cursos")
        columnas = [desc[0] for desc in cursor.description]
        filas = cursor.fetchall()
        cursor.close()

        cursos = [dict(zip(columnas, fila)) for fila in filas]
        return jsonify(cursos), 200
    except Exception as e:
        return jsonify({"error": f"Error al traer cursos: {str(e)}"}), 500


@app.route("/estadisticas_curso/<int:id_curso>", methods=["GET"])
@cross_origin()
def estadisticas_curso(id_curso):
    try:
        cursor = mysql.connection.cursor()
        sql = """
            SELECT a.tipo_asistencia_idtipo_asistencia, t.*
            FROM asistencia a
            INNER JOIN alumno al ON a.Alumno_idAlumno = al.idAlumno
            LEFT JOIN tipo_asistencia t ON a.tipo_asistencia_idtipo_asistencia = t.idtipo_asistencia
            WHERE al.Cursos_idCursos = %s
        """
        cursor.execute(sql, (id_curso,))
        columnas = [desc[0] for desc in cursor.description]
        filas = cursor.fetchall()
        cursor.close()

        total_registros = len(filas)
        if total_registros == 0:
            return jsonify({
                "entradas_registradas": 0,
                "llegadas_tarde": 0,
                "porcentaje_asistencia": 0,
                "porcentaje_inasistencia": 0
            }), 200

        presentes = 0
        tardes = 0

        for fila in filas:
            registro = dict(zip(columnas, fila))
            texto_fila = " ".join(str(v).lower() for v in registro.values() if v is not None)
            id_tipo = registro.get("tipo_asistencia_idtipo_asistencia")

            if "tarde" in texto_fila or id_tipo == 2:
                tardes += 1
            elif "presente" in texto_fila or id_tipo == 1:
                presentes += 1

        entradas_registradas = presentes + tardes
        porcentaje_asistencia = round((entradas_registradas / total_registros) * 100)
        porcentaje_inasistencia = 100 - porcentaje_asistencia

        return jsonify({
            "entradas_registradas": entradas_registradas,
            "llegadas_tarde": tardes,
            "porcentaje_asistencia": porcentaje_asistencia,
            "porcentaje_inasistencia": porcentaje_inasistencia
        }), 200

    except Exception as e:
        return jsonify({"error": f"Error al calcular estadísticas del curso: {str(e)}"}), 500


@app.route("/preceptor", methods=["POST"])
@cross_origin()
def insertar_preceptor():
    try:
        datos = request.get_json(force=True)
        nombre_usuario = datos["nombre_usuario"]
        email = datos["email"]
        contrasena = datos["contraseña"]

        cursor = mysql.connection.cursor()
        sql = "INSERT INTO Preceptor(nombre_usuario, email, contraseña) VALUES (%s, %s, %s);"
        cursor.execute(sql, (nombre_usuario, email, contrasena))
        mysql.connection.commit()
        cursor.close()

        return jsonify({"resultado": "Preceptor registrado correctamente"}), 201
    except Exception as e:
        return jsonify({"error": f"Error al guardar preceptor: {str(e)}"}), 500


@app.route("/alumno", methods=["POST"])
@cross_origin()
def insertar_alumno():
    try:
        datos = request.get_json(force=True)
        nombre = datos["nombre"]
        apellido = datos["apellido"]
        Cursos_idCursos = datos["Cursos_idCursos"]

        cursor = mysql.connection.cursor()
        sql = "INSERT INTO Alumno(nombre, apellido, Cursos_idCursos) VALUES (%s, %s, %s);"
        cursor.execute(sql, (nombre, apellido, Cursos_idCursos))
        mysql.connection.commit()
        cursor.close()

        return jsonify({"resultado": "Alumno registrado correctamente"}), 201
    except Exception as e:
        return jsonify({"error": f"Error al guardar alumno: {str(e)}"}), 500


@app.route("/api/alumnos", methods=["GET"])
@cross_origin()
def listar_alumnos():
    try:
        sql = "SELECT idAlumno, nombre, apellido FROM alumno"
        cursor = mysql.connection.cursor()
        cursor.execute(sql)
        resultado = cursor.fetchall()
        cursor.close()

        if not resultado:
            return jsonify([]), 200

        alumnos = []
        for row in resultado:
            alumnos.append({
                "id": row[0],
                "nombre": row[1],
                "apellido": row[2]
            })

        return jsonify(alumnos), 200

    except Exception as e:
        return jsonify({"error": f"Error al obtener alumnos: {str(e)}"}), 500


@app.route('/nueva_notificacion', methods=['POST'])
def nueva_notificacion():
    data = request.get_json()

    titulo = data.get('titulo')
    mensaje = data.get('mensaje')
    fecha = data.get('fecha')
    Alumno_idAlumno = data.get('Alumno_idAlumno')

    if not Alumno_idAlumno:
        return jsonify({"error": "El campo 'Alumno_idAlumno' es obligatorio."}), 400

    try:
        cursor = mysql.connection.cursor()
        sql = "INSERT INTO Notificacion(titulo, mensaje, fecha, Alumno_idAlumno) VALUES (%s, %s, %s, %s);"
        cursor.execute(sql, (titulo, mensaje, fecha, Alumno_idAlumno))
        mysql.connection.commit()
        cursor.close()

        return jsonify({
            "status": "Exito",
            "mensaje": "Notificación guardada en la base de datos correctamente."
        }), 201

    except Exception as e:
        return jsonify({
            "error": f"Error al registrar la notificación: {str(e)}"
        }), 500


@app.route("/probar_conexion_db", methods=["GET"])
def probar_conexion_db():
    try:
        cursor = mysql.connection.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        cursor.close()

        return jsonify({
            "conexion": "exitosa",
            "mensaje": "El backend pudo conectarse a MySQL correctamente"
        }), 200

    except Exception as e:
        print("ERROR DE CONEXION MYSQL:", str(e), flush=True)

        return jsonify({
            "conexion": "fallida",
            "mensaje": "No se pudo conectar con la base de datos"
        }), 500


# ============================================================
# NOVEDADES - SECRETARIA (SUBIDA A UPLOADS + URL EN MYSQL)
# ============================================================
@app.route("/api/novedades", methods=["GET", "POST", "OPTIONS"])
def gestionar_novedades():
    if request.method == "OPTIONS":
        return "", 200

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        if request.method == "GET":
            cursor.execute("""
                SELECT id, titulo, descripcion, fecha_creada, imagen
                FROM novedades
                ORDER BY id DESC
            """)
            filas = cursor.fetchall()
            novedades = [
                {
                    "id": fila[0],
                    "titulo": fila[1],
                    "descripcion": fila[2],
                    "fecha_creada": str(fila[3] or ""),
                    "imagen": str(fila[4] or "")
                }
                for fila in filas
            ]
            return jsonify({"novedades": novedades}), 200

        if request.content_type and "multipart/form-data" in request.content_type:
            titulo = str(request.form.get("titulo") or "").strip()
            descripcion = str(request.form.get("descripcion") or "").strip()
            imagen_texto = str(request.form.get("imagen") or "").strip()
            archivo = request.files.get("imagen")
        else:
            datos = request.get_json(silent=True) or {}
            titulo = str(datos.get("titulo") or "").strip()
            descripcion = str(datos.get("descripcion") or "").strip()
            imagen_texto = str(datos.get("imagen") or "").strip()
            archivo = None

        if not titulo or not descripcion:
            return jsonify({"error": "El título y la descripción son obligatorios."}), 400

        url_imagen = None

        if archivo and archivo.filename:
            if not extension_permitida(archivo.filename):
                return jsonify({
                    "error": "Formato no permitido. Usá png, jpg, jpeg, gif o webp."
                }), 400

            ext = archivo.filename.rsplit(".", 1)[1].lower()
            nombre_archivo = f"{uuid.uuid4().hex}.{ext}"
            os.makedirs(UPLOAD_FOLDER, exist_ok=True)
            ruta_completa = os.path.join(UPLOAD_FOLDER, nombre_archivo)
            archivo.save(ruta_completa)

            base_url = request.host_url.rstrip("/")
            if base_url.startswith("http://") and "railway.app" in base_url:
                base_url = "https://" + base_url[len("http://"):]
            url_imagen = f"{base_url}/uploads/{nombre_archivo}"
        elif imagen_texto.startswith(("https://", "http://")):
            url_imagen = imagen_texto

        fecha_str = date.today().isoformat()

        cursor.execute("""
            INSERT INTO novedades (titulo, descripcion, fecha_creada, imagen)
            VALUES (%s, %s, %s, %s)
        """, (titulo, descripcion, fecha_str, url_imagen))
        mysql.connection.commit()
        nuevo_id = cursor.lastrowid

        return jsonify({
            "mensaje": "Novedad guardada en la base de datos.",
            "novedad": {
                "id": nuevo_id,
                "titulo": titulo,
                "descripcion": descripcion,
                "fecha_creada": fecha_str,
                "imagen": url_imagen or ""
            }
        }), 201

    except Exception as e:
        if mysql and getattr(mysql, "connection", None):
            mysql.connection.rollback()
        print("ERROR EN /api/novedades:", repr(e), flush=True)
        return jsonify({"error": f"Error al procesar la novedad: {str(e)}"}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/api/novedades/<int:novedad_id>", methods=["DELETE", "OPTIONS"])
def eliminar_novedad(novedad_id):
    if request.method == "OPTIONS":
        return "", 200

    cursor = None
    try:
        cursor = mysql.connection.cursor()
        cursor.execute("DELETE FROM novedades WHERE id = %s", (novedad_id,))
        mysql.connection.commit()

        if cursor.rowcount == 0:
            return jsonify({"error": "Novedad no encontrada."}), 404

        return jsonify({"mensaje": "Novedad eliminada correctamente."}), 200

    except Exception as e:
        if mysql and getattr(mysql, "connection", None):
            mysql.connection.rollback()
        print("ERROR EN DELETE /api/novedades:", repr(e), flush=True)
        return jsonify({"error": f"Error al eliminar la novedad: {str(e)}"}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/login", methods=["POST", "OPTIONS"])
def iniciar_sesion():

    if request.method == "OPTIONS":
        return "", 200

    try:
        datos = request.get_json(silent=True) or {}

        email = datos.get("email", "").strip().lower()
        password = datos.get("password", "")

        if not email or not password:
            return jsonify({
                "error": "Ingresá tu correo y contraseña."
            }), 400

        if not email.endswith(DOMINIO_INSTITUCIONAL):
            return jsonify({
                "error": "Debes utilizar un correo institucional."
            }), 403

        usuario = obtener_usuario_por_email(email)

        if not usuario:
            usuario = registrar_usuario_institucional_automatico(
                email=email,
                password=password
            )

        contrasena_guardada = usuario[4]

        try:
            contrasena_valida = check_password_hash(
                contrasena_guardada,
                password
            )
        except (ValueError, TypeError):
            contrasena_valida = False

        if not contrasena_valida:
            contrasena_valida = (
                contrasena_guardada == password
            )

        if not contrasena_valida:
            return jsonify({
                "error": "Contraseña incorrecta."
            }), 401

        datos_usuario = preparar_respuesta_usuario(usuario)

        if not datos_usuario["rol"]:
            return jsonify({
                "error": "Tu cuenta no tiene un rol habilitado."
            }), 403

        token_sesion = crear_token_sesion(datos_usuario["id"])

        return jsonify({
            "mensaje": "Inicio de sesión exitoso.",
            "usuario": datos_usuario,
            "token": token_sesion
        }), 200

    except Exception as e:
        print("ERROR LOGIN:", str(e), flush=True)

        return jsonify({
            "error": "Error interno al iniciar sesión."
        }), 500


@app.route("/login/google", methods=["POST", "OPTIONS"])
def login_google():

    if request.method == "OPTIONS":
        return "", 200

    try:
        datos = request.get_json(silent=True) or {}

        credential = datos.get("credential")

        if not credential:
            return jsonify({
                "error": "No se recibió la credencial de Google."
            }), 400

        GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")

        if not GOOGLE_CLIENT_ID:
            return jsonify({
                "error": "Falta configurar GOOGLE_CLIENT_ID en Railway."
            }), 500

        informacion_google = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )

        google_email = informacion_google.get("email", "").strip().lower()
        email_verificado = informacion_google.get("email_verified", False)

        if not email_verificado:
            return jsonify({
                "error": "Google no pudo verificar tu correo."
            }), 403

        if not google_email.endswith(DOMINIO_INSTITUCIONAL):
            return jsonify({
                "error": "Debes utilizar un correo institucional (@sagradoalcal.edu.ar)."
            }), 403

        cursor = mysql.connection.cursor()

        sql = """
            SELECT
                u.id,
                u.nombre,
                u.apellido,
                u.email,
                u.contrasenia,
                u.google_email,
                r.nombre_rol
            FROM usuario u
            LEFT JOIN roles r ON u.rol_id = r.idINT
            WHERE LOWER(u.google_email) = LOWER(%s)
               OR LOWER(u.email) = LOWER(%s)
            LIMIT 1
        """

        cursor.execute(sql, (google_email, google_email))
        usuario = cursor.fetchone()
        cursor.close()

        if not usuario:
            return jsonify({
                "error": "No tenés una cuenta registrada en el sistema. Comunicate con Secretaría."
            }), 403

        return preparar_respuesta_usuario(usuario)

    except Exception as e:
        print("ERROR EN LOGIN GOOGLE:", str(e), flush=True)
        return jsonify({
            "error": "Ocurrió un error al iniciar sesión con Google."
        }), 500


@app.route("/login/google/movil", methods=["POST", "OPTIONS"])
def login_google_movil():

    if request.method == "OPTIONS":
        return "", 200

    try:
        datos = request.get_json(silent=True) or {}
        credential = datos.get("credential")

        if not credential:
            return jsonify({
                "error": "No se recibió la credencial de Google."
            }), 400

        GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")

        if not GOOGLE_CLIENT_ID:
            return jsonify({
                "error": "Falta configurar GOOGLE_CLIENT_ID en Railway."
            }), 500

        informacion_google = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )

        google_email = informacion_google.get(
            "email", ""
        ).strip().lower()

        email_verificado = informacion_google.get(
            "email_verified", False
        )

        if not email_verificado:
            return jsonify({
                "error": "Google no pudo verificar tu correo."
            }), 403

        if not google_email.endswith(DOMINIO_INSTITUCIONAL):
            return jsonify({
                "error": "Debes utilizar un correo institucional (@sagradoalcal.edu.ar)."
            }), 403

        cursor = mysql.connection.cursor()

        sql = """
            SELECT
                u.id,
                u.nombre,
                u.apellido,
                u.email,
                u.contrasenia,
                u.google_email,
                r.nombre_rol
            FROM usuario u
            LEFT JOIN roles r ON u.rol_id = r.idINT
            WHERE LOWER(u.email) = LOWER(%s)
               OR LOWER(u.google_email) = LOWER(%s)
            LIMIT 1
        """

        cursor.execute(sql, (google_email, google_email))
        usuario = cursor.fetchone()
        cursor.close()

        if not usuario:
            return jsonify({
                "error": "No tenés una cuenta registrada en el sistema. Comunicate con Secretaría."
            }), 403

        return preparar_respuesta_usuario(usuario)

    except Exception as e:
        print("ERROR EN LOGIN GOOGLE MOVIL:", str(e), flush=True)

        return jsonify({
            "error": "Ocurrió un error al iniciar sesión en la aplicación móvil."
        }), 500


# ==========================================
# PERFIL DEL EXALUMNO
# ==========================================

@app.route("/perfil", methods=["GET", "OPTIONS"])
def obtener_perfil():

    if request.method == "OPTIONS":
        return "", 200

    user_id = obtener_usuario_del_token()

    if not user_id:
        return jsonify({"error": "La sesión no es válida o venció."}), 401

    cursor = None

    try:
        cursor = mysql.connection.cursor()

        sql = """
            SELECT
                u.id,
                u.nombre,
                u.apellido,
                u.email,
                u.telefono,
                p.idperfil,
                p.es_exalumno,
                p.orientacion,
                r.nombre_rol
            FROM usuario u
            LEFT JOIN perfil p ON p.idperfil = u.perfil_idperfil
            LEFT JOIN roles r ON r.idINT = u.rol_id
            WHERE u.id = %s
            LIMIT 1
        """

        cursor.execute(sql, (user_id,))
        usuario = cursor.fetchone()

        if not usuario:
            return jsonify({"error": "No se encontró el usuario."}), 404

        if validar_rol(usuario[8]) != "ex_alumno":
            return jsonify({"error": "Esta sección es exclusiva para exalumnos."}), 403

        if usuario[5] is None:
            return jsonify({
                "error": "El usuario todavía no tiene un perfil asociado."
            }), 409

        return jsonify({
            "usuario": {
                "id": usuario[0],
                "nombre": usuario[1],
                "apellido": usuario[2],
                "email": usuario[3],
                "telefono": usuario[4] or "",
                "es_exalumno": bool(usuario[6]),
                "orientacion": usuario[7] or ""
            }
        }), 200

    except Exception as e:
        print("ERROR AL OBTENER PERFIL:", str(e), flush=True)
        return jsonify({"error": "No se pudo cargar el perfil."}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/perfil", methods=["PUT", "OPTIONS"])
def actualizar_perfil():

    if request.method == "OPTIONS":
        return "", 200

    user_id = obtener_usuario_del_token()

    if not user_id:
        return jsonify({"error": "La sesión no es válida o venció."}), 401

    datos = request.get_json(silent=True) or {}

    telefono = str(datos.get("telefono") or "").strip()
    es_exalumno = datos.get("es_exalumno")
    orientacion = datos.get("orientacion")

    if len(telefono) > 20:
        return jsonify({
            "error": "El teléfono no puede superar los 20 caracteres."
        }), 400

    if not isinstance(es_exalumno, bool):
        return jsonify({
            "error": "Tenés que confirmar si sos exalumno."
        }), 400

    if es_exalumno:
        if orientacion not in ["Técnica", "Economía"]:
            return jsonify({
                "error": "Seleccioná Técnica o Economía como orientación."
            }), 400
    else:
        orientacion = None

    cursor = None

    try:
        cursor = mysql.connection.cursor()

        sql_usuario = """
            SELECT
                u.perfil_idperfil,
                r.nombre_rol
            FROM usuario u
            LEFT JOIN roles r ON r.idINT = u.rol_id
            WHERE u.id = %s
            LIMIT 1
        """

        cursor.execute(sql_usuario, (user_id,))
        resultado = cursor.fetchone()

        if not resultado:
            return jsonify({"error": "No se encontró el usuario."}), 404

        perfil_id = resultado[0]
        rol = validar_rol(resultado[1])

        if rol != "ex_alumno":
            return jsonify({
                "error": "No tenés permiso para modificar este perfil."
            }), 403

        if perfil_id is None:
            return jsonify({
                "error": "El usuario no tiene un perfil asociado."
            }), 409

        cursor.execute(
            """
            UPDATE usuario
            SET telefono = %s
            WHERE id = %s
            """,
            (telefono or None, user_id)
        )

        cursor.execute(
            """
            UPDATE perfil
            SET es_exalumno = %s,
                orientacion = %s
            WHERE idperfil = %s
            """,
            (
                1 if es_exalumno else 0,
                orientacion,
                perfil_id
            )
        )

        mysql.connection.commit()

        return jsonify({
            "mensaje": "Perfil actualizado correctamente."
        }), 200

    except Exception as e:
        mysql.connection.rollback()
        print("ERROR AL ACTUALIZAR PERFIL:", str(e), flush=True)

        return jsonify({
            "error": "No se pudo guardar el perfil."
        }), 500

    finally:
        if cursor:
            cursor.close()

# ============================================================
# CARGA DE MATERIAS PENDIENTES - SECRETARIA Y CONDUCCION
# ============================================================

def autorizar_personal_administrativo():
    user_id = obtener_usuario_del_token()

    if not user_id:
        return None, None, (
            jsonify({"error": "La sesión no es válida o venció."}),
            401
        )

    cursor = None

    try:
        cursor = mysql.connection.cursor()

        cursor.execute("""
            SELECT r.nombre_rol
            FROM usuario u
            LEFT JOIN roles r ON r.idINT = u.rol_id
            WHERE u.id = %s
            LIMIT 1
        """, (user_id,))

        resultado = cursor.fetchone()

        if not resultado:
            return None, None, (
                jsonify({"error": "No se encontró el usuario."}),
                401
            )

        rol = validar_rol(resultado[0])

        if rol not in ("secretaria", "conduccion"):
            return None, None, (
                jsonify({"error": "No tenés permiso para realizar esta operación."}),
                403
            )

        return user_id, rol, None

    except Exception as e:
        print("ERROR AL VALIDAR PERSONAL:", str(e), flush=True)

        return None, None, (
            jsonify({"error": "No se pudo validar el permiso de acceso."}),
            500
        )

    finally:
        if cursor:
            cursor.close()


def obtener_datos_exalumno(cursor, usuario_id):
    cursor.execute("""
        SELECT
            u.id,
            u.nombre,
            u.apellido,
            u.email,
            e.idex_alumno,
            e.alumno_idAlumno,
            p.orientacion
        FROM usuario u
        INNER JOIN perfil p
            ON p.idperfil = u.perfil_idperfil
        INNER JOIN ex_alumno e
            ON e.perfil_idperfil = p.idperfil
        LEFT JOIN roles r
            ON r.idINT = u.rol_id
        WHERE u.id = %s
          AND p.es_exalumno = 1
          AND LOWER(REPLACE(r.nombre_rol, ' ', ''))
              IN ('exalumno', 'ex_alumno')
          AND p.orientacion IN ('Técnica', 'Economía')
        LIMIT 1
    """, (usuario_id,))

    return cursor.fetchone()


@app.route(
    "/api/secretaria/exalumnos",
    methods=["GET", "OPTIONS"]
)
def listar_exalumnos_secretaria():

    if request.method == "OPTIONS":
        return "", 200

    user_id, rol, error = autorizar_personal_administrativo()

    if error:
        return error

    cursor = None

    try:
        cursor = mysql.connection.cursor()

        cursor.execute("""
            SELECT
                u.id AS usuario_id,
                u.nombre,
                u.apellido,
                u.email,
                e.idex_alumno,
                e.alumno_idAlumno,
                p.orientacion,
                COUNT(DISTINCT mp.id) AS cantidad_materias
            FROM usuario u
            INNER JOIN perfil p
                ON p.idperfil = u.perfil_idperfil
            INNER JOIN ex_alumno e
                ON e.perfil_idperfil = p.idperfil
            LEFT JOIN roles r
                ON r.idINT = u.rol_id
            LEFT JOIN materias_pendientes mp
                ON mp.ex_alumno_idex_alumno = e.idex_alumno
            WHERE p.es_exalumno = 1
              AND p.orientacion IN ('Técnica', 'Economía')
              AND LOWER(REPLACE(r.nombre_rol, ' ', ''))
                  IN ('exalumno', 'ex_alumno')
            GROUP BY
                u.id,
                u.nombre,
                u.apellido,
                u.email,
                e.idex_alumno,
                e.alumno_idAlumno,
                p.orientacion
            ORDER BY u.apellido, u.nombre
        """)

        filas = cursor.fetchall()

        exalumnos = []

        for fila in filas:
            exalumnos.append({
                "usuario_id": fila[0],
                "nombre": fila[1],
                "apellido": fila[2],
                "email": fila[3],
                "idex_alumno": fila[4],
                "alumno_idAlumno": fila[5],
                "orientacion": fila[6],
                "cantidad_materias": fila[7]
            })

        return jsonify({"exalumnos": exalumnos}), 200

    except Exception as e:
        print("ERROR LISTANDO EXALUMNOS:", str(e), flush=True)

        return jsonify({
            "error": "No se pudieron consultar los exalumnos."
        }), 500

    finally:
        if cursor:
            cursor.close()


@app.route(
    "/api/secretaria/exalumnos/<int:usuario_id>/materias",
    methods=["GET", "OPTIONS"]
)
def obtener_materias_exalumno(usuario_id):

    if request.method == "OPTIONS":
        return "", 200

    user_id, rol, error = autorizar_personal_administrativo()

    if error:
        return error

    cursor = None

    try:
        cursor = mysql.connection.cursor()

        exalumno = obtener_datos_exalumno(cursor, usuario_id)

        if not exalumno:
            return jsonify({
                "error": "No se encontró un exalumno confirmado con orientación registrada."
            }), 404

        id_exalumno = exalumno[4]
        orientacion = exalumno[6]

        cursor.execute("""
            SELECT
                m.idMaterias,
                m.Materiascol,
                m.curso,
                m.orientacion
            FROM materias m
            WHERE LOWER(TRIM(m.orientacion)) = LOWER(TRIM(%s))
              AND m.curso IS NOT NULL
            ORDER BY
                CAST(LEFT(m.curso, 1) AS UNSIGNED),
                m.curso,
                m.idMaterias
        """, (orientacion,))

        filas_materias = cursor.fetchall()

        materias = []

        for fila in filas_materias:
            materias.append({
                "idMaterias": fila[0],
                "nombre": fila[1],
                "curso": fila[2],
                "orientacion": fila[3]
            })

        cursor.execute("""
            SELECT mp.materias_idmaterias
            FROM materias_pendientes mp
            INNER JOIN materias m ON m.idMaterias = mp.materias_idmaterias
            WHERE mp.ex_alumno_idex_alumno = %s
              AND LOWER(TRIM(m.orientacion)) = LOWER(TRIM(%s))
        """, (id_exalumno, orientacion))

        filas_pendientes = cursor.fetchall()

        materias_pendientes = [
            {"materias_idmaterias": fila[0]}
            for fila in filas_pendientes
        ]

        return jsonify({
            "exalumno": {
                "usuario_id": exalumno[0],
                "nombre": exalumno[1],
                "apellido": exalumno[2],
                "email": exalumno[3],
                "idex_alumno": exalumno[4],
                "alumno_idAlumno": exalumno[5],
                "orientacion": exalumno[6]
            },
            "materias": materias,
            "materias_pendientes": materias_pendientes
        }), 200

    except Exception as e:
        print("ERROR OBTENIENDO MATERIAS:", str(e), flush=True)

        return jsonify({
            "error": "No se pudieron consultar las materias."
        }), 500

    finally:
        if cursor:
            cursor.close()


@app.route(
    "/api/secretaria/materias-pendientes",
    methods=["POST", "OPTIONS"]
)
def guardar_materias_pendientes():

    if request.method == "OPTIONS":
        return "", 200

    user_id, rol, error = autorizar_personal_administrativo()

    if error:
        return error

    datos = request.get_json(silent=True) or {}

    usuario_id = datos.get("usuario_id")
    materias_ids = datos.get("materias_ids")

    if not usuario_id or not isinstance(materias_ids, list):
        return jsonify({"error": "Los datos recibidos no son válidos."}), 400

    try:
        usuario_id = int(usuario_id)
        materias_ids = list(set(int(x) for x in materias_ids))
    except (ValueError, TypeError):
        return jsonify({"error": "Hay identificadores inválidos."}), 400

    cursor = None

    try:
        cursor = mysql.connection.cursor()

        exalumno = obtener_datos_exalumno(cursor, usuario_id)

        if not exalumno:
            return jsonify({"error": "No se encontró el exalumno confirmado."}), 404

        id_exalumno = exalumno[4]
        id_alumno = exalumno[5]
        orientacion = exalumno[6]

        cursor.execute("""
            SELECT idMaterias
            FROM materias
            WHERE LOWER(TRIM(orientacion)) = LOWER(TRIM(%s))
              AND curso IS NOT NULL
        """, (orientacion,))

        ids_permitidos = {int(fila[0]) for fila in cursor.fetchall()}

        cursor.execute("""
            SELECT materias_idmaterias
            FROM materias_pendientes
            WHERE ex_alumno_idex_alumno = %s
        """, (id_exalumno,))

        ids_existentes = {
            int(fila[0]) for fila in cursor.fetchall()
        }

        nuevas = set(materias_ids) - ids_existentes

        if not nuevas.issubset(ids_permitidos):
            return jsonify({
                "error": "Hay materias que no corresponden a la orientación."
            }), 400

        for materia_id in nuevas:
            cursor.execute("""
                INSERT INTO materias_pendientes (
                    alumno_idAlumno,
                    materias_idmaterias,
                    estado,
                    ex_alumno_idex_alumno
                )
                VALUES (%s, %s, 'Pendiente', %s)
            """, (id_alumno, materia_id, id_exalumno))

        mysql.connection.commit()

        return jsonify({
            "mensaje": "Las nuevas materias pendientes se guardaron correctamente.",
            "cantidad_nuevas": len(nuevas)
        }), 200

    except Exception as e:
        mysql.connection.rollback()
        print("ERROR GUARDANDO MATERIAS:", str(e), flush=True)

        return jsonify({
            "error": "No se pudieron guardar las materias."
        }), 500

    finally:
        if cursor:
            cursor.close()

# ============================================================
# INSCRIPCIÓN A MESAS DE EXAMEN - EXALUMNOS
# ============================================================

@app.route("/api/exalumno/mesas-disponibles", methods=["GET", "OPTIONS"])
def obtener_mesas_exalumno():
    if request.method == "OPTIONS":
        return "", 200

    user_id = obtener_usuario_del_token()
    if not user_id:
        return jsonify({"error": "La sesión no es válida o venció."}), 401

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        exalumno = obtener_datos_exalumno(cursor, user_id)
        if not exalumno:
            return jsonify({
                "error": "No se encontró un perfil de exalumno confirmado con orientación."
            }), 404

        id_exalumno = exalumno[4]
        orientacion = exalumno[6]

        cursor.execute("""
            SELECT
                m.idMaterias,
                m.Materiascol,
                m.curso,
                m.orientacion,
                mp.estado AS estado_pendiente,
                im.idinscripcion_mesa,
                im.fecha_inscripcion,
                im.estado AS estado_inscripcion
            FROM materias_pendientes mp
            INNER JOIN materias m
                ON m.idMaterias = mp.materias_idmaterias
            LEFT JOIN inscripcion_mesa im
                ON im.materias_idMaterias = m.idMaterias
               AND im.ex_alumno_idex_alumno = mp.ex_alumno_idex_alumno
            WHERE mp.ex_alumno_idex_alumno = %s
              AND LOWER(TRIM(m.orientacion)) = LOWER(TRIM(%s))
            ORDER BY
                CAST(LEFT(m.curso, 1) AS UNSIGNED),
                m.curso,
                m.idMaterias
        """, (id_exalumno, orientacion))

        filas = cursor.fetchall()
        materias = []

        for fila in filas:
            fecha_ins = (
                fila[6].strftime("%Y-%m-%d %H:%M:%S")
                if hasattr(fila[6], "strftime")
                else (str(fila[6]) if fila[6] else None)
            )
            materias.append({
                "idMaterias": fila[0],
                "nombre": fila[1],
                "curso": fila[2],
                "orientacion": fila[3],
                "estado_pendiente": fila[4],
                "idinscripcion_mesa": fila[5],
                "fecha_inscripcion": fecha_ins,
                "estado_inscripcion": fila[7]
            })

        return jsonify({
            "exalumno": {
                "usuario_id": exalumno[0],
                "idex_alumno": exalumno[4],
                "nombre": exalumno[1],
                "apellido": exalumno[2],
                "email": exalumno[3],
                "orientacion": exalumno[6]
            },
            "materias": materias
        }), 200

    except Exception as e:
        print("ERROR OBTENIENDO MESAS EXALUMNO:", str(e), flush=True)
        return jsonify({"error": "No se pudieron cargar las materias pendientes."}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/api/exalumno/inscribir-mesa", methods=["POST", "OPTIONS"])
def inscribir_mesa_exalumno():
    if request.method == "OPTIONS":
        return "", 200

    user_id = obtener_usuario_del_token()
    if not user_id:
        return jsonify({"error": "La sesión no es válida o venció."}), 401

    datos = request.get_json(silent=True) or {}
    materias_ids = datos.get("materias_ids")

    if not isinstance(materias_ids, list) or len(materias_ids) == 0:
        return jsonify({"error": "Seleccioná al menos una materia para inscribirte."}), 400

    try:
        materias_ids = list(set(int(x) for x in materias_ids))
    except (ValueError, TypeError):
        return jsonify({"error": "Hay identificadores de materias inválidos."}), 400

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        exalumno = obtener_datos_exalumno(cursor, user_id)
        if not exalumno:
            return jsonify({"error": "No se encontró el perfil del exalumno."}), 404

        id_exalumno = exalumno[4]
        orientacion = exalumno[6]

        cursor.execute("""
            SELECT mp.materias_idmaterias
            FROM materias_pendientes mp
            INNER JOIN materias m ON m.idMaterias = mp.materias_idmaterias
            WHERE mp.ex_alumno_idex_alumno = %s
              AND LOWER(TRIM(m.orientacion)) = LOWER(TRIM(%s))
        """, (id_exalumno, orientacion))

        ids_habilitados = {int(fila[0]) for fila in cursor.fetchall()}

        if not set(materias_ids).issubset(ids_habilitados):
            return jsonify({
                "error": "Alguna de las materias seleccionadas no figura como pendiente en tu orientación."
            }), 400

        cursor.execute("""
            SELECT materias_idMaterias
            FROM inscripcion_mesa
            WHERE ex_alumno_idex_alumno = %s
        """, (id_exalumno,))

        ya_inscriptas = {int(fila[0]) for fila in cursor.fetchall()}
        nuevas = set(materias_ids) - ya_inscriptas

        for materia_id in nuevas:
            cursor.execute("""
                INSERT INTO inscripcion_mesa (
                    fecha_inscripcion,
                    estado,
                    materias_idMaterias,
                    ex_alumno_idex_alumno
                )
                VALUES (NOW(), 'Pendiente', %s, %s)
            """, (materia_id, id_exalumno))

        mysql.connection.commit()

        return jsonify({
            "mensaje": "Inscripción registrada correctamente.",
            "cantidad_nuevas": len(nuevas)
        }), 201

    except Exception as e:
        mysql.connection.rollback()
        print("ERROR INSCRIBIENDO EN MESA:", str(e), flush=True)
        return jsonify({"error": "No se pudo registrar la inscripción."}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/api/exalumno/baja-mesa", methods=["POST", "OPTIONS"])
def baja_mesa_exalumno():
    if request.method == "OPTIONS":
        return "", 200

    user_id = obtener_usuario_del_token()
    if not user_id:
        return jsonify({"error": "La sesión no es válida o venció."}), 401

    datos = request.get_json(silent=True) or {}
    materias_ids = datos.get("materias_ids")

    if not isinstance(materias_ids, list) or len(materias_ids) == 0:
        return jsonify({"error": "No se indicaron materias para dar de baja."}), 400

    try:
        materias_ids = list(set(int(x) for x in materias_ids))
    except (ValueError, TypeError):
        return jsonify({"error": "Identificadores inválidos."}), 400

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        exalumno = obtener_datos_exalumno(cursor, user_id)
        if not exalumno:
            return jsonify({"error": "No se encontró el perfil del exalumno."}), 404

        id_exalumno = exalumno[4]
        placeholders = ", ".join(["%s"] * len(materias_ids))

        cursor.execute(f"""
            DELETE FROM inscripcion_mesa
            WHERE ex_alumno_idex_alumno = %s
              AND materias_idMaterias IN ({placeholders})
        """, [id_exalumno] + materias_ids)

        mysql.connection.commit()

        return jsonify({"mensaje": "Inscripción dada de baja correctamente."}), 200

    except Exception as e:
        mysql.connection.rollback()
        print("ERROR DANDO DE BAJA MESA:", str(e), flush=True)
        return jsonify({"error": "No se pudo dar de baja la inscripción."}), 500

    finally:
        if cursor:
            cursor.close()


# ============================================================
# PANEL DE SECRETARÍA: INSCRIPTOS Y ARMADO DE MESAS
# ============================================================

@app.route("/api/secretaria/inscriptos", methods=["GET", "OPTIONS"])
def listar_inscriptos_mesa_secretaria():
    if request.method == "OPTIONS":
        return "", 200

    user_id, rol, error = autorizar_personal_administrativo()
    if error:
        return error

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        cursor.execute("""
            SELECT
                im.idinscripcion_mesa,
                im.fecha_inscripcion,
                im.estado,
                m.idMaterias,
                m.Materiascol AS materia_nombre,
                m.curso,
                m.orientacion,
                e.idex_alumno,
                u.id AS usuario_id,
                u.nombre,
                u.apellido,
                u.email
            FROM inscripcion_mesa im
            INNER JOIN materias m
                ON m.idMaterias = im.materias_idMaterias
            INNER JOIN ex_alumno e
                ON e.idex_alumno = im.ex_alumno_idex_alumno
            INNER JOIN perfil p
                ON p.idperfil = e.perfil_idperfil
            INNER JOIN usuario u
                ON u.perfil_idperfil = p.idperfil
            ORDER BY im.fecha_inscripcion DESC, m.curso, m.Materiascol
        """)

        filas = cursor.fetchall()
        inscriptos = []

        for fila in filas:
            fecha_ins = (
                fila[1].strftime("%Y-%m-%d %H:%M:%S")
                if hasattr(fila[1], "strftime")
                else str(fila[1] or "")
            )
            inscriptos.append({
                "idinscripcion_mesa": fila[0],
                "fecha_inscripcion": fecha_ins,
                "estado": fila[2],
                "idMaterias": fila[3],
                "materia": fila[4],
                "curso": fila[5],
                "orientacion": fila[6],
                "idex_alumno": fila[7],
                "usuario_id": fila[8],
                "alumno": f"{fila[9] or ''} {fila[10] or ''}".strip(),
                "email": fila[11]
            })

        return jsonify({"inscriptos": inscriptos}), 200

    except Exception as e:
        print("ERROR LISTANDO INSCRIPTOS SECRETARIA:", str(e), flush=True)
        return jsonify({"error": "No se pudieron consultar los exalumnos inscriptos."}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/api/secretaria/armar-mesa", methods=["POST", "OPTIONS"])
def armar_mesa_secretaria():
    if request.method == "OPTIONS":
        return "", 200

    user_id, rol, error = autorizar_personal_administrativo()
    if error:
        return error

    datos = request.get_json(silent=True) or {}
    curso_codigo = str(datos.get("curso") or "").strip()
    materia_nombre = str(datos.get("materia") or "").strip()

    if not curso_codigo or not materia_nombre:
        return jsonify({"error": "Faltan datos de curso o materia."}), 400

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        cursor.execute("""
            SELECT idMaterias, Materiascol, curso
            FROM materias
            WHERE LOWER(TRIM(Materiascol)) = LOWER(TRIM(%s))
              AND LOWER(TRIM(curso)) = LOWER(TRIM(%s))
            LIMIT 1
        """, (materia_nombre, curso_codigo))

        fila_materia = cursor.fetchone()
        if not fila_materia:
            return jsonify({
                "error": f"No se encontró la materia '{materia_nombre}' ({curso_codigo}) en la base de datos."
            }), 404

        id_materia = int(fila_materia[0])
        nombre_materia_db = fila_materia[1]

        cursor.execute("""
            SELECT idCursos
            FROM cursos
            WHERE LOWER(TRIM(nombre_curso)) = LOWER(TRIM(%s))
            LIMIT 1
        """, (curso_codigo,))
        fila_curso = cursor.fetchone()
        if not fila_curso:
            return jsonify({
                "error": f"No se encontró el curso '{curso_codigo}' en la tabla cursos."
            }), 404

        id_curso = int(fila_curso[0])

        cursor.execute("""
            SELECT idmaterias_cursos
            FROM materias_cursos
            WHERE cursos_idCursos = %s
              AND materias_idMaterias = %s
            LIMIT 1
        """, (id_curso, id_materia))

        existente = cursor.fetchone()
        if existente:
            id_materias_cursos = existente[0]
        else:
            cursor.execute("""
                INSERT INTO materias_cursos (cursos_idCursos, materias_idMaterias)
                VALUES (%s, %s)
            """, (id_curso, id_materia))
            id_materias_cursos = cursor.lastrowid

        cursor.execute("""
            SELECT
                im.idinscripcion_mesa,
                e.idex_alumno,
                u.nombre,
                u.apellido,
                u.email
            FROM inscripcion_mesa im
            INNER JOIN ex_alumno e ON e.idex_alumno = im.ex_alumno_idex_alumno
            INNER JOIN perfil p ON p.idperfil = e.perfil_idperfil
            INNER JOIN usuario u ON u.perfil_idperfil = p.idperfil
            WHERE im.materias_idMaterias = %s
        """, (id_materia,))

        inscriptos_materia = cursor.fetchall()

        cursor.execute("""
            UPDATE inscripcion_mesa
            SET estado = 'Confirmado'
            WHERE materias_idMaterias = %s
        """, (id_materia,))

        mysql.connection.commit()

        exalumnos_mesa = [
            {
                "idinscripcion_mesa": row[0],
                "idex_alumno": row[1],
                "nombre": f"{row[2] or ''} {row[3] or ''}".strip(),
                "email": row[4]
            }
            for row in inscriptos_materia
        ]

        return jsonify({
            "mensaje": "Mesa armada y registrada en materias_cursos correctamente.",
            "idmaterias_cursos": id_materias_cursos,
            "cursos_idCursos": id_curso,
            "materias_idMaterias": id_materia,
            "materia_nombre": nombre_materia_db,
            "exalumnos": exalumnos_mesa
        }), 201

    except Exception as e:
        mysql.connection.rollback()
        print("ERROR ARMANDO MESA SECRETARIA:", str(e), flush=True)
        return jsonify({"error": f"No se pudo registrar la mesa en Railway: {str(e)}"}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/api/exalumno/confirmar-asistencia-mesa", methods=["POST", "OPTIONS"])
def confirmar_asistencia_mesa_exalumno():
    if request.method == "OPTIONS":
        return "", 200

    user_id = obtener_usuario_del_token()
    if not user_id:
        return jsonify({"error": "La sesión no es válida o venció."}), 401

    datos = request.get_json(silent=True) or {}
    id_inscripcion = datos.get("idinscripcion_mesa")

    if not id_inscripcion:
        return jsonify({"error": "Falta el identificador de la inscripción."}), 400

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        exalumno = obtener_datos_exalumno(cursor, user_id)
        if not exalumno:
            return jsonify({"error": "No se encontró el perfil del exalumno."}), 404

        id_exalumno = exalumno[4]

        cursor.execute("""
            SELECT idinscripcion_mesa, estado
            FROM inscripcion_mesa
            WHERE idinscripcion_mesa = %s
              AND ex_alumno_idex_alumno = %s
            LIMIT 1
        """, (int(id_inscripcion), id_exalumno))

        fila = cursor.fetchone()
        if not fila:
            return jsonify({"error": "No se encontró la inscripción solicitada."}), 404

        if fila[1] != "Confirmado":
            return jsonify({
                "error": "Esta mesa todavía no fue armada por Secretaría o ya fue confirmada por vos."
            }), 400

        cursor.execute("""
            UPDATE inscripcion_mesa
            SET estado = 'Inscripto'
            WHERE idinscripcion_mesa = %s
              AND ex_alumno_idex_alumno = %s
        """, (int(id_inscripcion), id_exalumno))

        mysql.connection.commit()

        return jsonify({
            "mensaje": "¡Asistencia confirmada! Tu inscripción definitiva quedó registrada."
        }), 200

    except Exception as e:
        mysql.connection.rollback()
        print("ERROR CONFIRMANDO ASISTENCIA EXALUMNO:", str(e), flush=True)
        return jsonify({"error": "No se pudo confirmar la asistencia a la mesa."}), 500

    finally:
        if cursor:
            cursor.close()


# ============================================================
# CALENDARIO - EVENTOS (ADMIN / USUARIO)
# ============================================================
@app.route("/api/calendario", methods=["GET", "POST", "OPTIONS"])
def gestionar_calendario():
    if request.method == "OPTIONS":
        return "", 200

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        if request.method == "GET":
            cursor.execute("""
                SELECT id, titulo, fecha, hora_inicio, hora_fin, tipo, descripcion, fecha_creada
                FROM calendario
                ORDER BY fecha ASC, hora_inicio ASC, id ASC
            """)
            filas = cursor.fetchall()
            eventos = [
                {
                    "id": fila[0],
                    "titulo": fila[1],
                    "fecha": str(fila[2] or ""),
                    "hora_inicio": str(fila[3] or ""),
                    "hora_fin": str(fila[4] or ""),
                    "tipo": str(fila[5] or "verde"),
                    "descripcion": str(fila[6] or ""),
                    "fecha_creada": str(fila[7] or "")
                }
                for fila in filas
            ]
            return jsonify({"eventos": eventos}), 200

        datos = request.get_json(silent=True) or {}
        titulo = str(datos.get("titulo") or "").strip()
        fecha = str(datos.get("fecha") or "").strip()
        tipo = str(datos.get("tipo") or "verde").strip().lower()
        hora_inicio = "" if tipo == "verde" else str(datos.get("hora_inicio") or "").strip()
        hora_fin = "" if tipo == "verde" else str(datos.get("hora_fin") or "").strip()
        descripcion = str(datos.get("descripcion") or "").strip()

        if tipo not in ("verde", "rosa", "azul"):
            tipo = "verde"

        if not titulo or not fecha:
            return jsonify({"error": "El título y la fecha son obligatorios."}), 400

        fecha_creada = date.today().isoformat()

        cursor.execute("""
            INSERT INTO calendario (titulo, fecha, hora_inicio, hora_fin, tipo, descripcion, fecha_creada)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (
            titulo,
            fecha,
            hora_inicio or None,
            hora_fin or None,
            tipo,
            descripcion or None,
            fecha_creada
        ))
        mysql.connection.commit()
        nuevo_id = cursor.lastrowid

        return jsonify({
            "mensaje": "Evento guardado en el calendario.",
            "evento": {
                "id": nuevo_id,
                "titulo": titulo,
                "fecha": fecha,
                "hora_inicio": hora_inicio,
                "hora_fin": hora_fin,
                "tipo": tipo,
                "descripcion": descripcion,
                "fecha_creada": fecha_creada
            }
        }), 201

    except Exception as e:
        if mysql and getattr(mysql, "connection", None):
            mysql.connection.rollback()
        print("ERROR EN /api/calendario:", repr(e), flush=True)
        return jsonify({"error": f"Error al procesar el evento: {str(e)}"}), 500

    finally:
        if cursor:
            cursor.close()


@app.route("/api/calendario/<int:evento_id>", methods=["PUT", "DELETE", "OPTIONS"])
def modificar_o_eliminar_evento_calendario(evento_id):
    if request.method == "OPTIONS":
        return "", 200

    cursor = None
    try:
        cursor = mysql.connection.cursor()

        if request.method == "DELETE":
            cursor.execute("DELETE FROM calendario WHERE id = %s", (evento_id,))
            mysql.connection.commit()

            if cursor.rowcount == 0:
                return jsonify({"error": "Evento no encontrado."}), 404

            return jsonify({"mensaje": "Evento eliminado correctamente."}), 200

        datos = request.get_json(silent=True) or {}
        titulo = str(datos.get("titulo") or "").strip()
        fecha = str(datos.get("fecha") or "").strip()
        tipo = str(datos.get("tipo") or "verde").strip().lower()
        hora_inicio = "" if tipo == "verde" else str(datos.get("hora_inicio") or "").strip()
        hora_fin = "" if tipo == "verde" else str(datos.get("hora_fin") or "").strip()
        descripcion = str(datos.get("descripcion") or "").strip()

        if tipo not in ("verde", "rosa", "azul"):
            tipo = "verde"

        if not titulo or not fecha:
            return jsonify({"error": "El título y la fecha son obligatorios."}), 400

        cursor.execute("""
            UPDATE calendario
            SET titulo = %s,
                fecha = %s,
                hora_inicio = %s,
                hora_fin = %s,
                tipo = %s,
                descripcion = %s
            WHERE id = %s
        """, (
            titulo,
            fecha,
            hora_inicio or None,
            hora_fin or None,
            tipo,
            descripcion or None,
            evento_id
        ))
        mysql.connection.commit()

        if cursor.rowcount == 0:
            return jsonify({"error": "Evento no encontrado."}), 404

        return jsonify({
            "mensaje": "Evento actualizado correctamente.",
            "evento": {
                "id": evento_id,
                "titulo": titulo,
                "fecha": fecha,
                "hora_inicio": hora_inicio,
                "hora_fin": hora_fin,
                "tipo": tipo,
                "descripcion": descripcion
            }
        }), 200

    except Exception as e:
        if mysql and getattr(mysql, "connection", None):
            mysql.connection.rollback()
        print("ERROR EN /api/calendario/<id>:", repr(e), flush=True)
        return jsonify({"error": f"Error al actualizar/eliminar el evento: {str(e)}"}), 500

    finally:
        if cursor:
            cursor.close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)