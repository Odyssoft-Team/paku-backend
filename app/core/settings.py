import os
from typing import Optional

from dotenv import load_dotenv

from app.core import flags

load_dotenv(".env.local", override=True)  # local overrides — ignored if file absent
load_dotenv()  # fallback: .env (Docker lo inyecta directamente, no necesita este archivo)


class Settings:
    APP_NAME: str = os.getenv("APP_NAME", "Paku Backend")
    ENV: str = os.getenv("ENV", "development")
    # Apagado por defecto: en true imprime cada consulta SQL (con datos de clientes) y devuelve trazas en los 500.
    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"
    ROOT_PATH: str = os.getenv("ROOT_PATH", "")

    # Feature 0027 (registro con DNI) y feature 0029: DNI_OBLIGATORIO ya no se lee del entorno. Es el interruptor
    # «dni_required» de la configuración general (Paku Admin), apagado por defecto. Ver la propiedad al final de la clase.
    # Consulta de DNI (autocompletar nombres): límites por usuario y caché en memoria.
    DNI_CONSULTAS_POR_HORA: int = int(os.getenv("DNI_CONSULTAS_POR_HORA", "5"))
    DNI_DISTINTOS_POR_DIA: int = int(os.getenv("DNI_DISTINTOS_POR_DIA", "3"))
    DNI_CACHE_HORAS: int = int(os.getenv("DNI_CACHE_HORAS", "24"))
    # Datos Perú (PAKU-USERS-007): POST {DATOSPERU_URL}/v1/dni/consulta con la clave de cliente de Paku (solo el
    # servicio dni_simple; nunca el token de administrador). Sin URL o sin clave, la consulta responde 503.
    DATOSPERU_URL: str = os.getenv("DATOSPERU_URL", "").rstrip("/")
    DATOSPERU_API_KEY: str = os.getenv("DATOSPERU_API_KEY", "")
    DATOSPERU_TIMEOUT_SEGUNDOS: float = float(os.getenv("DATOSPERU_TIMEOUT_SEGUNDOS", "5"))
    # Integración con HCVet (feature 0028, bloque C). Paku Backend es el único que habla con HCVet; la clave (prefijo
    # hcv_) nunca llega a los frontends. Apagada por defecto: con HCVET_INTEGRACION_ACTIVA=false se registran los
    # consentimientos y las operaciones pendientes, pero no se envía nada (Paku funciona igual sin HCVet).
    HCVET_URL: str = os.getenv("HCVET_URL", "").rstrip("/")
    HCVET_API_KEY: str = os.getenv("HCVET_API_KEY", "")
    HCVET_TIMEOUT_SEGUNDOS: float = float(os.getenv("HCVET_TIMEOUT_SEGUNDOS", "10"))
    # HCVET_INTEGRACION_ACTIVA (feature 0029): interruptor «hcvet_integration_active» de la configuración general,
    # apagado por defecto. Ver la propiedad al final de la clase.

    # Interruptores administrables desde Paku Admin (feature 0029): se leen de la configuración persistente, sin
    # reiniciar. El setter solo cambia la copia en memoria (pruebas); el admin los cambia con PATCH /admin/settings.
    @property
    def DNI_OBLIGATORIO(self) -> bool:  # noqa: N802
        return flags.valor("dni_required")

    @DNI_OBLIGATORIO.setter
    def DNI_OBLIGATORIO(self, activo: bool) -> None:  # noqa: N802
        flags.fijar("dni_required", activo)

    @property
    def HCVET_INTEGRACION_ACTIVA(self) -> bool:  # noqa: N802
        return flags.valor("hcvet_integration_active")

    @HCVET_INTEGRACION_ACTIVA.setter
    def HCVET_INTEGRACION_ACTIVA(self, activo: bool) -> None:  # noqa: N802
        flags.fijar("hcvet_integration_active", activo)

    # Database
    DATABASE_URL: Optional[str] = os.getenv("DATABASE_URL")
    
    # Security
    SECRET_KEY: str = os.getenv("SECRET_KEY", "your-secret-key-change-in-production")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    
    # CORS
    CORS_ORIGINS: list[str] = os.getenv("CORS_ORIGINS", "*").split(",")

    # GCS
    GCS_BUCKET: Optional[str] = os.getenv("GCS_BUCKET")
    _GCS_SIGNED_URL_TTL_RAW: str = os.getenv("GCS_SIGNED_URL_TTL_SECONDS", "300")
    try:
        GCS_SIGNED_URL_TTL_SECONDS: int = int(_GCS_SIGNED_URL_TTL_RAW)
    except ValueError:
        GCS_SIGNED_URL_TTL_SECONDS: int = 300

    # Firebase (social auth — Google, Apple, Facebook)
    FIREBASE_CREDENTIALS_JSON: Optional[str] = os.getenv("FIREBASE_CREDENTIALS_JSON")

    # Streaming / WebRTC
    # STREAMING_DEV: replace static TURN credentials with dynamic generation in production.
    STREAMING_SIGNALING_URL: str = os.getenv("STREAMING_SIGNALING_URL", "wss://stream.paku.com.pe/ws")
    STREAMING_SECRET: str = os.getenv("STREAMING_SECRET", "streaming-secret-change-in-production")

    # Cada cuántos días puede el dueño cambiar el peso de su mascota (feature 0006)
    PET_WEIGHT_CHANGE_COOLDOWN_DAYS: int = int(os.getenv("PET_WEIGHT_CHANGE_COOLDOWN_DAYS", "30"))
    STREAMING_STUN_URL: str = os.getenv(
        "STREAMING_STUN_URL",
        "stun:stream.paku.com.pe:5349,stun:stream.paku.com.pe:3478",
    )
    STREAMING_TURN_URLS: str = os.getenv(
        "STREAMING_TURN_URLS",
        "turns:stream.paku.com.pe:5349,turn:stream.paku.com.pe:3478",
    )
    STREAMING_TURN_USERNAME: str = os.getenv("STREAMING_TURN_USERNAME", "pakuuser")
    STREAMING_TURN_CREDENTIAL: str = os.getenv("STREAMING_TURN_CREDENTIAL", "pakupassword")

    # Push: "expo" envía push reales (Expo); "mock" solo los escribe en el log. Independiente de ENV para
    # poder probar push en desarrollo sin cambiar DEBUG, logs, etc. Sin valor: "expo" en producción y
    # "mock" en el resto (comportamiento anterior).
    PUSH_PROVIDER: str = (os.getenv("PUSH_PROVIDER") or ("expo" if ENV == "production" else "mock")).strip().lower()

    # Llave Fernet para cifrar credenciales de integraciones (API key de Resend, etc.; feature 0018). Varias separadas
    # por coma para rotar: la primera cifra. Generar con:
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    CREDENTIALS_ENCRYPTION_KEY: Optional[str] = os.getenv("CREDENTIALS_ENCRYPTION_KEY")

    # Tracking — Google Routes API
    # Dejar vacío para deshabilitar el endpoint GET /tracking/orders/{id}/route.
    # Obtener en: https://console.cloud.google.com/apis/credentials
    GOOGLE_ROUTES_API_KEY: Optional[str] = os.getenv("GOOGLE_ROUTES_API_KEY")

    # Geo — búsqueda de direcciones con Google Places API (New) + Geocoding (feature 0002).
    # Clave de servidor restringida a esas dos APIs. Vacía → /geo/places/* y /geo/geocode
    # responden 503 GEO_UNAVAILABLE y la app sigue sin sugerencias.
    GOOGLE_PLACES_API_KEY: Optional[str] = os.getenv("GOOGLE_PLACES_API_KEY")
    # Límites por usuario para controlar el gasto (contadores en memoria, una instancia).
    GEO_AUTOCOMPLETE_PER_MINUTE: int = int(os.getenv("GEO_AUTOCOMPLETE_PER_MINUTE", "60"))
    GEO_AUTOCOMPLETE_PER_DAY: int = int(os.getenv("GEO_AUTOCOMPLETE_PER_DAY", "300"))
    GEO_LOOKUP_PER_DAY: int = int(os.getenv("GEO_LOOKUP_PER_DAY", "30"))
    GEO_CACHE_TTL_SECONDS: int = int(os.getenv("GEO_CACHE_TTL_SECONDS", "86400"))

    # culqi-python — microservicio de pagos (server-to-server, ver POST /orders/{id}/pay)
    # Producción: nombre del servicio en docker-compose.yml (platform/) + su puerto INTERNO
    # de contenedor (no el publicado al host para nginx) — ver servicio "culqi-backend".
    CULQI_PYTHON_BASE_URL: str = os.getenv("CULQI_PYTHON_BASE_URL", "http://culqi-backend:8080")
    CULQI_PYTHON_SERVICE_API_KEY: str = os.getenv("CULQI_PYTHON_SERVICE_API_KEY", "")
    # Segundo culqi-python, con las llaves del comercio de la APP (Culqi afilia web y app por separado).
    # Vacíos = la app sigue cobrando por el de la web (ver app/core/payment_channel.py).
    CULQI_PYTHON_APP_BASE_URL: str = os.getenv("CULQI_PYTHON_APP_BASE_URL", "")
    CULQI_PYTHON_APP_SERVICE_API_KEY: str = os.getenv("CULQI_PYTHON_APP_SERVICE_API_KEY", "")


settings = Settings()
