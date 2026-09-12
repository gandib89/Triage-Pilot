from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class _IdentityAnonThrottle(AnonRateThrottle):
    identity_field = None

    def get_cache_key(self, request, view):
        ident = self.get_ident(request)
        value = str(request.data.get(self.identity_field, '')).strip().lower()
        if not value:
            return self.cache_format % {'scope': self.scope, 'ident': ident}
        return self.cache_format % {
            'scope': self.scope,
            'ident': f'{ident}:{value[:254]}',
        }


class LoginRateThrottle(AnonRateThrottle):
    """Blunts credential stuffing against /api/token/."""
    scope = 'login'


class LoginAccountRateThrottle(_IdentityAnonThrottle):
    scope = 'login_account'
    identity_field = 'username'


class RegisterRateThrottle(AnonRateThrottle):
    """Blunts mass account creation against /api/register/."""
    scope = 'register'


class TriageRetryThrottle(UserRateThrottle):
    """Each call runs two LLM inferences against the one shared Ollama
    process — without this a user loop could pin it indefinitely."""
    scope = 'triage_retry'


class PasswordResetRateThrottle(AnonRateThrottle):
    """Covers both the request and confirm steps — confirm doubles as
    brute-force protection on the 6-digit code itself."""
    scope = 'password_reset'


class VerifyOTPThrottle(_IdentityAnonThrottle):
    scope = 'verify_otp'
    identity_field = 'username'


class ResendOTPThrottle(_IdentityAnonThrottle):
    scope = 'resend_otp'
    identity_field = 'username'


class TicketCreateThrottle(UserRateThrottle):
    scope = 'ticket_create'


class TicketMessageThrottle(UserRateThrottle):
    scope = 'ticket_message'


class TokenRefreshThrottle(AnonRateThrottle):
    scope = 'token_refresh'
