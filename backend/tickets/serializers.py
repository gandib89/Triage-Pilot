import uuid
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.utils import get_md5_hash_password
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from .models import (
    DecisionLog, DocumentChunk, PasswordResetCode, Ticket,
    TicketMessage, TokenFamily, UserProfile,
)
from .otp import send_otp_email, send_password_reset_email
from .knowledge_base import KB_ARTICLES


def citation_details(sources, snapshots=None):
    """Turn stored source IDs into evidence a reviewer can recognise."""
    values = sources if isinstance(sources, list) else [sources] if sources else []
    source_ids = [str(source) for source in values]
    snapshots_by_id = {
        snapshot.citation_id: snapshot for snapshot in (snapshots or [])
    }
    static_articles = {article['id']: article for article in KB_ARTICLES}
    chunk_ids = [int(source[3:]) for source in source_ids
                 if source.startswith('DOC') and source[3:].isdigit()]
    chunks = {
        f'DOC{chunk.pk}': chunk
        for chunk in DocumentChunk.objects.filter(pk__in=chunk_ids).only(
            'id', 'document_name', 'page', 'section', 'content')
    }

    details = []
    for source_id in source_ids:
        snapshot = snapshots_by_id.get(source_id)
        article = static_articles.get(source_id)
        chunk = chunks.get(source_id)
        if snapshot:
            details.append({
                'id': source_id,
                'title': snapshot.title,
                'excerpt': snapshot.excerpt,
                'context': snapshot.context_excerpt,
                'document_version': snapshot.document_version,
                'location': ' · '.join(filter(None, [
                    f'p. {snapshot.page}' if snapshot.page else '',
                    snapshot.section,
                ])) or 'Knowledge base article',
            })
        elif article:
            details.append({
                'id': source_id,
                'title': article['title'],
                'excerpt': article['content'][:280],
                'location': 'Knowledge base article',
            })
        elif chunk:
            details.append({
                'id': source_id,
                'title': chunk.document_name,
                'excerpt': chunk.content[:280],
                'location': ' · '.join(filter(None, [
                    f'p. {chunk.page}', chunk.section,
                ])),
            })
        else:
            details.append({
                'id': source_id,
                'title': source_id,
                'excerpt': 'The cited source is no longer available in the knowledge base.',
                'location': 'Unavailable source',
            })
    return details


class TicketSerializer(serializers.ModelSerializer):
    resolution = serializers.SerializerMethodField()
    created_by_username = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = ['id', 'subject', 'body', 'category', 'urgency', 'status',
                  'created_at', 'updated_at', 'resolution', 'created_by_username']
        read_only_fields = [
            'id', 'category', 'urgency', 'status', 'created_at', 'updated_at',
            'resolution', 'created_by_username',
        ]

    def validate_subject(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Subject cannot be blank.')
        return value

    def validate_body(self, value):
        value = value.strip()
        if len(value) < 10:
            raise serializers.ValidationError('Please provide at least 10 characters.')
        if len(value) > 10_000:
            raise serializers.ValidationError('Ticket details cannot exceed 10,000 characters.')
        return value

    def get_created_by_username(self, obj):
        return obj.created_by.username if obj.created_by else None

    def get_resolution(self, obj):
        """The customer-facing reply, once staff has approved or edited one.
        None for a rejected decision — nothing was sent to the customer."""
        decisions = [
            item for item in obj.decisions.all()
            if item.human_decision in ('approved', 'edited')
        ]
        decision = max(
            decisions,
            key=lambda item: item.decided_at or item.created_at,
            default=None,
        )
        if not decision:
            return None
        return {
            'reply': decision.edited_action or decision.proposed_action,
            'sources': decision.sources_used,
            'source_details': citation_details(
                decision.sources_used, decision.citation_snapshots.all()),
            'decided_at': decision.decided_at,
        }


class TicketMessageSerializer(serializers.ModelSerializer):
    sender_username = serializers.SerializerMethodField()
    sender_role = serializers.SerializerMethodField()

    class Meta:
        model = TicketMessage
        fields = ['id', 'sender_username', 'sender_role', 'body', 'created_at']
        read_only_fields = ['id', 'sender_username', 'sender_role', 'created_at']

    def get_sender_role(self, obj):
        if obj.sender_role_snapshot:
            return obj.sender_role_snapshot
        profile = getattr(obj.sender, 'profile', None)
        return profile.role if profile else 'customer'

    def get_sender_username(self, obj):
        return obj.sender_username_snapshot or (obj.sender.username if obj.sender else 'Deleted user')

    def validate_body(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Message cannot be blank.')
        if len(value) > 5_000:
            raise serializers.ValidationError('Message cannot exceed 5,000 characters.')
        return value


class DecisionLogSerializer(serializers.ModelSerializer):
    ticket = TicketSerializer(read_only=True)
    reviewed_by_username = serializers.CharField(
        source='reviewed_by.username', read_only=True, allow_null=True)
    triage_job_state = serializers.SerializerMethodField()
    source_details = serializers.SerializerMethodField()

    class Meta:
        model = DecisionLog
        fields = ['id', 'ticket', 'agent_reasoning', 'proposed_action',
                  'human_decision', 'sources_used', 'edited_action',
                  'source_details',
                  'triage_error', 'triage_job_state', 'reviewed_by_username',
                  'decided_at', 'created_at']
        read_only_fields = fields

    def get_triage_job_state(self, obj):
        try:
            return obj.triage_job.state
        except (AttributeError, ObjectDoesNotExist):
            return None

    def get_source_details(self, obj):
        return citation_details(obj.sources_used, obj.citation_snapshots.all())


class DecisionLogDecideSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(
        choices=['approved', 'rejected', 'edited'])
    edited_action = serializers.CharField(
        required=False, allow_blank=False)

    def validate(self, data):
        if data['decision'] == 'edited' and not data.get('edited_action'):
            raise serializers.ValidationError(
                {'edited_action': 'Required when decision is "edited".'})
        return data


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Adds the user's role to the JWT so the frontend can gate on it, and
    blocks sign-in for accounts that haven't confirmed their email yet."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        profile = getattr(user, 'profile', None)
        token['role'] = profile.role if profile else 'customer'
        # Starts a fresh reuse-detection family for this login session; each
        # refresh rotation carries the same family_id forward (see
        # CookieTokenRefreshSerializer below).
        outstanding = OutstandingToken.objects.get(jti=token['jti'])
        TokenFamily.objects.create(outstanding_token=outstanding, family_id=uuid.uuid4())
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        profile = getattr(self.user, 'profile', None)
        if profile and not profile.email_verified:
            raise serializers.ValidationError({
                'detail': 'Please verify your email before signing in.',
                'code': 'email_not_verified',
            })
        return data


class RegisterSerializer(serializers.ModelSerializer):
    """
    Public self-service signup — always creates a 'customer' account.
    Staff (agent/admin) accounts are provisioned via Django admin, never
    through this endpoint, so role is not accepted as input here.

    The account is created immediately but can't sign in until the emailed
    OTP is confirmed via /api/verify-otp/.
    """
    password = serializers.CharField(write_only=True, min_length=8)
    email = serializers.EmailField(required=True)

    class Meta:
        model = User
        fields = ['username', 'email', 'password']

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('An account with this email already exists.')
        return value

    def validate(self, attrs):
        candidate = User(username=attrs.get('username'), email=attrs.get('email'))
        try:
            validate_password(attrs.get('password'), user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data):
        # Sending inside the transaction means an SMTP failure rolls back the
        # account instead of leaving an unusable half-registration.
        with transaction.atomic():
            user = User.objects.create_user(**validated_data)
            profile = user.profile
            profile.role = 'customer'
            profile.email_verified = False
            profile.save(update_fields=['role', 'email_verified'])
            code = profile.generate_otp()
            send_otp_email(user, code)
        return user


class VerifyOTPSerializer(serializers.Serializer):
    username = serializers.CharField()
    otp = serializers.CharField(min_length=6, max_length=6)

    def validate(self, data):
        try:
            user = User.objects.get(username=data['username'])
        except User.DoesNotExist:
            raise serializers.ValidationError({'detail': 'That code is invalid or has expired.'})

        try:
            profile = UserProfile.objects.select_for_update().get(user=user)
        except UserProfile.DoesNotExist:
            raise serializers.ValidationError({'detail': 'That code is invalid or has expired.'})
        if profile.email_verified:
            raise serializers.ValidationError({'detail': 'Email is already verified.'})
        if not profile.verify_otp(data['otp']):
            raise serializers.ValidationError({'otp': 'That code is invalid or has expired.'})

        data['user'] = user
        return data


class ResendOTPSerializer(serializers.Serializer):
    username = serializers.CharField()

    def validate(self, data):
        try:
            user = User.objects.get(username=data['username'])
        except User.DoesNotExist:
            data['user'] = None
            data['profile'] = None
            return data

        try:
            profile = UserProfile.objects.select_for_update().get(user=user)
        except UserProfile.DoesNotExist:
            data['user'] = None
            data['profile'] = None
            return data
        if profile.email_verified:
            data['user'] = None
            data['profile'] = None
            return data

        remaining = profile.otp_cooldown_remaining()
        if remaining:
            data['user'] = None
            data['profile'] = None
            return data

        data['user'] = user
        data['profile'] = profile
        return data


class PasswordResetRequestSerializer(serializers.Serializer):
    """
    Always succeeds from the caller's point of view — whether or not the
    email matches an account is never revealed, so this can't be used to
    enumerate registered users.
    """
    email = serializers.EmailField()

    def save(self):
        try:
            user = User.objects.filter(
                email__iexact=self.validated_data['email']).order_by('id').first()
        except (TypeError, ValueError):
            return
        if not user:
            return
        with transaction.atomic():
            code = PasswordResetCode.issue(user)
            send_password_reset_email(user, code.raw_code)


class PasswordResetConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.CharField(min_length=6, max_length=6)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_new_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value

    def validate(self, data):
        try:
            user = User.objects.filter(email__iexact=data['email']).order_by('id').first()
        except (TypeError, ValueError):
            raise serializers.ValidationError({'detail': 'That code is invalid or has expired.'})
        if not user:
            raise serializers.ValidationError({'detail': 'That code is invalid or has expired.'})
        data['user'] = user
        return data

    def save(self):
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=self.validated_data['user'].pk)
            reset_code = PasswordResetCode.objects.select_for_update().filter(
                user=user, used=False).order_by('-created_at').first()
            if not reset_code or not reset_code.verify(self.validated_data['code']):
                raise serializers.ValidationError(
                    {'detail': 'That code is invalid or has expired.'})

            try:
                validate_password(self.validated_data['new_password'], user=user)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'new_password': list(exc.messages)}) from exc

            user.set_password(self.validated_data['new_password'])
            user.save(update_fields=['password'])
            reset_code.used = True
            reset_code.save(update_fields=['used'])
            PasswordResetCode.objects.filter(user=user, used=False).update(used=True)

            # Explicitly revoke every refresh session as defense in depth; the
            # password-hash claim also invalidates already-issued access JWTs.
            for outstanding in OutstandingToken.objects.filter(user=user):
                BlacklistedToken.objects.get_or_create(token=outstanding)


class CookieTokenRefreshSerializer(serializers.Serializer):
    """
    Reads the refresh token from the httpOnly cookie (via context['request'])
    instead of the request body, and adds reuse-family revocation on top of
    SimpleJWT's built-in rotate/blacklist: if the incoming token's jti is
    already blacklisted — meaning it was already rotated once — every
    OutstandingToken sharing its login family is blacklisted too, since we
    can no longer tell the legitimate holder from whoever replayed it.
    """

    def validate(self, attrs):
        raw_token = self.context['request'].COOKIES.get(settings.REFRESH_TOKEN_COOKIE_NAME)
        if not raw_token:
            raise InvalidToken('Refresh token missing.')

        old_jti = self._peek_jti(raw_token)

        try:
            refresh = RefreshToken(raw_token)
        except TokenError as e:
            if old_jti and BlacklistedToken.objects.filter(token__jti=old_jti).exists():
                self._revoke_family(old_jti)
            raise InvalidToken('Refresh token is invalid, expired, or was already used.') from e

        user_id = refresh.payload.get(jwt_settings.USER_ID_CLAIM)
        try:
            user = get_user_model().objects.get(**{jwt_settings.USER_ID_FIELD: user_id})
        except get_user_model().DoesNotExist:
            raise InvalidToken('No active account found for the given token.')
        if not jwt_settings.USER_AUTHENTICATION_RULE(user):
            raise InvalidToken('No active account found for the given token.')
        if (jwt_settings.CHECK_REVOKE_TOKEN
                and refresh.payload.get(jwt_settings.REVOKE_TOKEN_CLAIM)
                != get_md5_hash_password(user.password)):
            try:
                refresh.blacklist()
            except AttributeError:
                pass
            raise InvalidToken('The account password has changed; sign in again.')

        data = {'access': str(refresh.access_token)}

        if jwt_settings.ROTATE_REFRESH_TOKENS:
            if jwt_settings.BLACKLIST_AFTER_ROTATION:
                refresh.blacklist()
            refresh.set_jti()
            refresh.set_exp()
            refresh.set_iat()
            refresh.outstand()
            data['refresh'] = str(refresh)
            self._carry_family(old_jti, refresh['jti'])

        return data

    @staticmethod
    def _peek_jti(raw_token):
        """Signature/exp-verified decode, used only to read jti — safe to
        trust even when the full Token() construction below is about to
        reject the token as blacklisted."""
        try:
            return token_backend.decode(raw_token, verify=True).get('jti')
        except Exception:
            return None

    @staticmethod
    def _carry_family(old_jti, new_jti):
        if not old_jti:
            return
        try:
            family_id = TokenFamily.objects.get(outstanding_token__jti=old_jti).family_id
        except TokenFamily.DoesNotExist:
            family_id = uuid.uuid4()
        new_outstanding = OutstandingToken.objects.get(jti=new_jti)
        TokenFamily.objects.update_or_create(
            outstanding_token=new_outstanding, defaults={'family_id': family_id})

    @staticmethod
    def _revoke_family(compromised_jti):
        try:
            family_id = TokenFamily.objects.get(outstanding_token__jti=compromised_jti).family_id
        except TokenFamily.DoesNotExist:
            return
        family_tokens = OutstandingToken.objects.filter(family__family_id=family_id)
        for outstanding in family_tokens:
            BlacklistedToken.objects.get_or_create(token=outstanding)
