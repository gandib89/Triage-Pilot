from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import viewsets, status, generics, permissions
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from .models import Ticket, DecisionLog, TicketMessage, TriageJob
from .serializers import (
    TicketSerializer, TicketMessageSerializer, DecisionLogSerializer,
    DecisionLogDecideSerializer, CustomTokenObtainPairSerializer,
    CookieTokenRefreshSerializer,
    RegisterSerializer, VerifyOTPSerializer, ResendOTPSerializer,
    PasswordResetRequestSerializer, PasswordResetConfirmSerializer,
)
from .jobs import enqueue_triage
from .otp import send_otp_email
from .throttles import (
    LoginRateThrottle, LoginAccountRateThrottle, RegisterRateThrottle,
    TriageRetryThrottle, PasswordResetRateThrottle, VerifyOTPThrottle,
    ResendOTPThrottle, TicketCreateThrottle, TicketMessageThrottle,
    TokenRefreshThrottle,
)


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = 'The resource changed before this operation completed.'
    default_code = 'conflict'


def _require_trusted_cookie_origin(request):
    """Protect cookie-authenticated mutations from sibling-site CSRF."""
    origin = request.headers.get('Origin')
    if not origin:
        return
    allowed = set(settings.CORS_ALLOWED_ORIGINS) | set(settings.CSRF_TRUSTED_ORIGINS)
    if origin not in allowed:
        raise PermissionDenied('Untrusted request origin.')


def _set_refresh_cookie(response, refresh_str):
    response.set_cookie(
        settings.REFRESH_TOKEN_COOKIE_NAME, refresh_str,
        max_age=int(jwt_settings.REFRESH_TOKEN_LIFETIME.total_seconds()),
        httponly=True, secure=settings.REFRESH_TOKEN_COOKIE_SECURE,
        samesite='Strict', path=settings.REFRESH_TOKEN_COOKIE_PATH,
    )


def _clear_refresh_cookie(response):
    response.delete_cookie(settings.REFRESH_TOKEN_COOKIE_NAME, path=settings.REFRESH_TOKEN_COOKIE_PATH)


class IsSupportStaff(permissions.BasePermission):
    """Allows access only to authenticated agent/admin accounts."""

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        profile = getattr(user, 'profile', None)
        return bool(profile and profile.is_staff_role)


class CustomTokenObtainPairView(TokenObtainPairView):
    """Same login flow as SimpleJWT's view, but the refresh token is moved
    out of the response body into an httpOnly cookie before it reaches the
    client — the access token is the only thing the SPA ever sees."""
    serializer_class = CustomTokenObtainPairSerializer
    throttle_classes = [LoginRateThrottle, LoginAccountRateThrottle]

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        refresh = response.data.pop('refresh', None)
        if refresh:
            _set_refresh_cookie(response, refresh)
        return response


class CookieTokenRefreshView(TokenRefreshView):
    """POST /api/token/refresh/ — refresh token comes from the httpOnly
    cookie, not the body. See CookieTokenRefreshSerializer for the
    reuse-family revocation this adds on top of SimpleJWT's rotation."""
    serializer_class = CookieTokenRefreshSerializer
    throttle_classes = [TokenRefreshThrottle]

    def post(self, request, *args, **kwargs):
        _require_trusted_cookie_origin(request)
        serializer = self.get_serializer(data={}, context={'request': request})
        serializer.is_valid(raise_exception=True)
        response = Response({'access': serializer.validated_data['access']},
                             status=status.HTTP_200_OK)
        if 'refresh' in serializer.validated_data:
            _set_refresh_cookie(response, serializer.validated_data['refresh'])
        return response


class LogoutView(APIView):
    """POST /api/logout/ — blacklists the current refresh token and clears
    its cookie. No-op (still 200) if there's no cookie to act on, so a
    double logout or an already-expired session isn't an error."""
    permission_classes = [AllowAny]

    def post(self, request):
        _require_trusted_cookie_origin(request)
        raw_token = request.COOKIES.get(settings.REFRESH_TOKEN_COOKIE_NAME)
        if raw_token:
            try:
                RefreshToken(raw_token).blacklist()
            except TokenError:
                pass
        response = Response({'detail': 'Logged out.'}, status=status.HTTP_200_OK)
        _clear_refresh_cookie(response)
        return response


class RegisterView(generics.CreateAPIView):
    """Public self-service signup for customers (ticket submitters)."""
    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    throttle_classes = [RegisterRateThrottle]


class VerifyOTPView(generics.GenericAPIView):
    """POST /api/verify-otp/ — confirms the emailed code and unlocks sign-in."""
    serializer_class = VerifyOTPSerializer
    permission_classes = [AllowAny]
    throttle_classes = [VerifyOTPThrottle]

    def post(self, request):
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
        return Response({'detail': 'Email verified successfully.'}, status=status.HTTP_200_OK)


class ResendOTPView(generics.GenericAPIView):
    """POST /api/resend-otp/ — issues a fresh code, subject to a cooldown."""
    serializer_class = ResendOTPSerializer
    permission_classes = [AllowAny]
    throttle_classes = [ResendOTPThrottle]

    def post(self, request):
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            user = serializer.validated_data['user']
            profile = serializer.validated_data['profile']
            if user and profile:
                code = profile.generate_otp()
                send_otp_email(user, code)
        return Response(
            {'detail': 'If that account can be verified, a code is on its way.'},
            status=status.HTTP_200_OK)


class PasswordResetRequestView(generics.GenericAPIView):
    """POST /api/password-reset/ — always 200, regardless of whether the
    email is registered, so this endpoint can't be used to enumerate accounts."""
    serializer_class = PasswordResetRequestSerializer
    permission_classes = [AllowAny]
    throttle_classes = [PasswordResetRateThrottle]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {'detail': 'If that email is registered, a reset code is on its way.'},
            status=status.HTTP_200_OK)


class PasswordResetConfirmView(generics.GenericAPIView):
    """POST /api/password-reset/confirm/ — body: email, code, new_password."""
    serializer_class = PasswordResetConfirmSerializer
    permission_classes = [AllowAny]
    throttle_classes = [PasswordResetRateThrottle]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({'detail': 'Password updated. You can sign in now.'}, status=status.HTTP_200_OK)


class TicketViewSet(viewsets.ModelViewSet):
    queryset = Ticket.objects.filter(deleted_at__isnull=True).prefetch_related(
        'decisions__citation_snapshots')
    serializer_class = TicketSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'post', 'delete', 'head', 'options']

    def get_queryset(self):
        queryset = super().get_queryset()
        profile = getattr(self.request.user, 'profile', None)
        if profile and profile.is_staff_role:
            return queryset
        return queryset.filter(created_by=self.request.user)

    def get_throttles(self):
        if self.action == 'triage':
            return [TriageRetryThrottle()]
        if self.action == 'create':
            return [TicketCreateThrottle()]
        if self.action == 'messages' and self.request.method == 'POST':
            return [TicketMessageThrottle()]
        return super().get_throttles()

    def get_permissions(self):
        if self.action == 'triage':
            return [IsSupportStaff()]
        return super().get_permissions()

    def perform_create(self, serializer):
        with transaction.atomic():
            ticket = serializer.save(created_by=self.request.user)
            decision = DecisionLog.objects.create(
                ticket=ticket, agent_reasoning='', proposed_action='')
            TriageJob.objects.create(decision=decision)

    def perform_destroy(self, instance):
        """Soft-delete a closed ticket while preserving its audit history."""
        if instance.status != 'closed':
            raise PermissionDenied('Only closed tickets can be deleted.')
        instance.deleted_at = timezone.now()
        instance.save(update_fields=['deleted_at', 'updated_at'])

    @action(detail=True, methods=['post'])
    def triage(self, request, pk=None):
        """
        POST /api/tickets/{id}/triage/
        Re-runs the agent over a ticket whose triage failed or never finished.
        The first run is kicked off automatically on create, so this is the
        retry path, not the normal one.
        """
        ticket = self.get_object()
        if ticket.status == 'closed':
            raise Conflict('Closed tickets cannot be triaged.')
        decision = ticket.decisions.order_by('-created_at').first()

        if decision is None:
            decision = DecisionLog.objects.create(
                ticket=ticket, agent_reasoning='', proposed_action='')
        elif decision.human_decision:
            return Response(
                {'success': False,
                 'error': 'This ticket has already been decided by a human.'},
                status=status.HTTP_400_BAD_REQUEST)

        job = enqueue_triage(decision.pk, reset_attempts=True)
        return Response({
            'success': True,
            'ticket_id': ticket.id,
            'decision_log_id': decision.id,
            'job_id': job.id,
            'job_state': job.state,
        }, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=['get', 'post'])
    def messages(self, request, pk=None):
        """
        GET  /api/tickets/{id}/messages/ — the follow-up thread.
        POST /api/tickets/{id}/messages/ — add a follow-up message.
        Visibility matches the ticket itself: its owner, or any staff account.
        """
        ticket = self.get_object()

        if request.method == 'POST':
            serializer = TicketMessageSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            with transaction.atomic():
                ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
                profile = getattr(request.user, 'profile', None)
                is_staff_sender = bool(profile and profile.is_staff_role)

                if not is_staff_sender and self._consecutive_customer_messages(ticket) >= 3:
                    return Response(
                        {'detail': 'Please wait for a staff reply before sending more follow-ups.'},
                        status=status.HTTP_429_TOO_MANY_REQUESTS)

                message = TicketMessage.objects.create(
                    ticket=ticket, sender=request.user,
                    sender_username_snapshot=request.user.username,
                    sender_role_snapshot=profile.role if profile else 'customer',
                    body=serializer.validated_data['body'])

                # Only a previously human-approved ticket can move through the
                # follow-up loop. A generic staff message can never approve an
                # undecided AI proposal.
                has_human_approval = ticket.decisions.filter(
                    human_decision__in=['approved', 'edited']).exists()
                if is_staff_sender and ticket.status == 'in_review' and has_human_approval:
                    ticket.status = 'approved'
                    ticket.save(update_fields=['status', 'updated_at'])
                elif not is_staff_sender and ticket.status == 'approved':
                    ticket.status = 'in_review'
                    ticket.save(update_fields=['status', 'updated_at'])

            return Response(
                TicketMessageSerializer(message).data, status=status.HTTP_201_CREATED)

        return Response(
            TicketMessageSerializer(ticket.messages.all(), many=True).data)

    @staticmethod
    def _consecutive_customer_messages(ticket):
        """How many customer messages in a row sit at the end of the thread,
        with no staff reply since. Caps follow-up spam before staff responds."""
        count = 0
        for message in ticket.messages.select_related('sender__profile').order_by('-created_at'):
            sender_profile = getattr(message.sender, 'profile', None)
            was_staff = (
                message.sender_role_snapshot in ('staff', 'admin')
                or bool(sender_profile and sender_profile.is_staff_role)
            )
            if was_staff:
                break
            count += 1
        return count

    @action(detail=True, methods=['post'])
    def close(self, request, pk=None):
        """
        POST /api/tickets/{id}/close/
        Lets the customer who submitted the ticket mark it closed. Staff
        don't get this button — they use approve/reject on the decision.
        """
        target = self.get_object()
        with transaction.atomic():
            ticket = Ticket.objects.select_for_update().get(pk=target.pk)
            if ticket.created_by_id != request.user.id:
                return Response(
                    {'detail': 'Only the ticket owner can close it.'},
                    status=status.HTTP_403_FORBIDDEN)
            if ticket.status == 'closed':
                return Response(
                    {'detail': 'Ticket is already closed.'},
                    status=status.HTTP_400_BAD_REQUEST)

            ticket.status = 'closed'
            ticket.save(update_fields=['status', 'updated_at'])
            TriageJob.objects.filter(
                decision__ticket=ticket,
                state__in=['queued', 'running'],
            ).update(
                state='cancelled', locked_at=None, worker_id='',
                last_error_code='', updated_at=timezone.now(),
            )
        return Response(TicketSerializer(ticket).data)


class DecisionLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = DecisionLog.objects.select_related(
        'ticket', 'reviewed_by', 'triage_job').filter(ticket__deleted_at__isnull=True).prefetch_related(
            'citation_snapshots', 'ticket__decisions__citation_snapshots')
    serializer_class = DecisionLogSerializer
    permission_classes = [IsSupportStaff]

    def get_queryset(self):
        queryset = super().get_queryset()
        status_param = self.request.query_params.get('status')
        if status_param == 'pending':
            # Never decided, or reopened by a customer follow-up after being
            # decided — both need staff attention.
            queryset = queryset.exclude(ticket__status='closed').filter(
                Q(human_decision__isnull=True) | Q(ticket__status='in_review'))
        return queryset

    @action(detail=True, methods=['post'])
    def decide(self, request, pk=None):
        """
        POST /api/decisions/{id}/decide/
        Body: {"decision": "approved" | "rejected" | "edited", "edited_action"?: string}
        Records the human decision and updates the linked ticket's status.
        """
        serializer = DecisionLogDecideSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        decision = serializer.validated_data['decision']
        with transaction.atomic():
            decision_log = DecisionLog.objects.select_for_update().select_related(
                'ticket').get(pk=self.get_object().pk)
            ticket = Ticket.objects.select_for_update().get(pk=decision_log.ticket_id)
            if decision_log.human_decision:
                raise Conflict('This decision has already been reviewed.')
            if decision_log.triage_error or not decision_log.proposed_action:
                raise Conflict('Triage must finish successfully before a decision can be recorded.')
            if not decision_log.reply_drafted:
                if decision == 'approved':
                    raise Conflict(
                        'There is no drafted reply to approve. Choose Edit and '
                        'write the reply to the customer, or reject.')
                if (decision == 'edited'
                        and serializer.validated_data['edited_action'].strip()
                        == decision_log.proposed_action.strip()):
                    raise Conflict(
                        'That is the internal note. Write your own reply to the customer.')

            decision_log.human_decision = decision
            decision_log.edited_action = (
                serializer.validated_data['edited_action'] if decision == 'edited' else None)
            decision_log.decided_at = timezone.now()
            decision_log.reviewed_by = request.user
            ticket.status = 'rejected' if decision == 'rejected' else 'approved'

            decision_log.save(update_fields=[
                'human_decision', 'edited_action', 'decided_at', 'reviewed_by'])
            ticket.save(update_fields=['status', 'updated_at'])

        return Response(
            DecisionLogSerializer(decision_log).data,
            status=status.HTTP_200_OK
        )
