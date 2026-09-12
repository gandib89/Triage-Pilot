"""
URL configuration for backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.db import connection
from django.db.utils import OperationalError
from django.http import JsonResponse
from django.urls import path, include
import json
import urllib.request
from tickets.views import (
    CustomTokenObtainPairView, CookieTokenRefreshView, LogoutView,
    RegisterView, VerifyOTPView, ResendOTPView,
    PasswordResetRequestView, PasswordResetConfirmView,
)


def livez(request):
    """Process liveness only; dependency outages must not cause restart loops."""
    return JsonResponse({'status': 'ok'})


def readyz(request):
    """Readiness checks the database, Ollama, and required local models."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except OperationalError:
        return JsonResponse({'status': 'error', 'database': 'unreachable'}, status=503)

    try:
        request_obj = urllib.request.Request(f"{settings.OLLAMA_HOST.rstrip('/')}/api/tags")
        with urllib.request.urlopen(request_obj, timeout=3) as response:
            payload = json.load(response)
        installed = {
            model.get('name') or model.get('model')
            for model in payload.get('models', [])
        }
        required = {settings.OLLAMA_CHAT_MODEL, settings.OLLAMA_EMBED_MODEL}
        missing = sorted(required - installed)
        if missing:
            return JsonResponse(
                {'status': 'error', 'ollama': 'required_models_missing'}, status=503)
    except Exception:
        return JsonResponse({'status': 'error', 'ollama': 'unreachable'}, status=503)
    return JsonResponse({'status': 'ok', 'database': 'ok', 'ollama': 'ok'})


urlpatterns = [
    path('livez/', livez, name='livez'),
    path('readyz/', readyz, name='readyz'),
    path('healthz/', readyz, name='healthz'),
    path('admin/', admin.site.urls),
    path('api/token/', CustomTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', CookieTokenRefreshView.as_view(), name='token_refresh'),
    path('api/logout/', LogoutView.as_view(), name='logout'),
    path('api/register/', RegisterView.as_view(), name='register'),
    path('api/verify-otp/', VerifyOTPView.as_view(), name='verify_otp'),
    path('api/resend-otp/', ResendOTPView.as_view(), name='resend_otp'),
    path('api/password-reset/', PasswordResetRequestView.as_view(), name='password_reset_request'),
    path('api/password-reset/confirm/', PasswordResetConfirmView.as_view(), name='password_reset_confirm'),
    path('api/', include('tickets.urls'))
]

if settings.DEBUG:
    # Production knowledge-base files are intentionally not public. Configure
    # private object storage or an authenticated download endpoint if staff
    # need to retrieve originals outside Django admin.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
