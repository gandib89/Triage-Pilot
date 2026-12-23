import secrets
import uuid
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import User
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils import timezone
from pgvector.django import VectorField
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

OTP_LIFETIME = timedelta(minutes=10)
OTP_RESEND_COOLDOWN = timedelta(seconds=60)
MAX_CODE_ATTEMPTS = 5
MAX_KB_UPLOAD_BYTES = 10 * 1024 * 1024


def _new_numeric_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _code_digest(user_id: int, code: str, purpose: str) -> str:
    return salted_hmac(
        purpose, f"{user_id}:{code}", algorithm='sha256'
    ).hexdigest()


def validate_pdf_upload(upload):
    """Reject oversized or deceptively named knowledge-base uploads."""
    if upload.size > MAX_KB_UPLOAD_BYTES:
        raise ValidationError('PDF uploads must be 10 MB or smaller.')
    position = upload.tell()
    try:
        upload.seek(0)
        signature = upload.read(5)
    finally:
        upload.seek(position)
    if signature != b'%PDF-':
        raise ValidationError('Only valid PDF files are accepted.')


class Ticket(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('in_review', 'In Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('closed', 'Closed'),
    ]

    CATEGORY_CHOICES = [
        ('technical', 'Technical'),
        ('billing', 'Billing'),
        ('account', 'Account'),
        ('general', 'General'),
    ]

    URGENCY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]

    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, related_name='tickets',
        null=True, blank=True,
        help_text="The customer who submitted this ticket.")
    subject = models.CharField(max_length=255)
    body = models.TextField()
    category = models.CharField(
        max_length=50, choices=CATEGORY_CHOICES, null=True, blank=True)
    urgency = models.CharField(
        max_length=50, choices=URGENCY_CHOICES, null=True, blank=True)
    status = models.CharField(
        max_length=50, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    def __str__(self) -> str:
        return str(self.subject) if self.subject else "Untitled Ticket"

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', '-created_at'], name='ticket_status_created_idx'),
            models.Index(fields=['created_by', '-created_at'], name='ticket_owner_created_idx'),
        ]


class DocumentChunk(models.Model):
    """
    A chunk of an ingested knowledge-base document, with its embedding.

    PostgreSQL reads the fixed-dimension pgvector column with exact cosine
    ordering. The normalized JSON vector is a temporary compatibility copy for
    rollback and SQLite tests and can be removed after production validation.
    """
    document_name = models.CharField(
        max_length=255, db_index=True,
        help_text="Source file the chunk came from.")
    knowledge_document = models.ForeignKey(
        'KnowledgeDocument', on_delete=models.SET_NULL, related_name='chunks',
        null=True, blank=True,
        help_text='Stable uploaded document this indexed chunk belongs to.')
    source_identifier = models.CharField(
        max_length=36, blank=True, db_index=True,
        help_text='Stable identity of the source across document versions.')
    document_version = models.CharField(
        max_length=64, blank=True, db_index=True,
        help_text='SHA-256 of the exact source bytes used for this chunk.')
    stable_chunk_id = models.CharField(
        max_length=64, null=True, blank=True, unique=True,
        help_text='Content/version-derived citation identity.')
    page = models.PositiveIntegerField(
        help_text="1-based page number in the source document.")
    section = models.CharField(
        max_length=255, blank=True, default='',
        help_text="Nearest heading above the chunk, if one was detected.")
    chunk_index = models.PositiveIntegerField(
        help_text="Position of the chunk within its document.")
    content = models.TextField()
    parent_content = models.TextField(
        blank=True, default='',
        help_text='Larger section context supplied after focused-chunk retrieval.')
    token_count = models.PositiveIntegerField(
        help_text="Estimated tokens in the chunk (~4 chars per token).")
    category = models.CharField(
        max_length=50, choices=Ticket.CATEGORY_CHOICES,
        null=True, blank=True, db_index=True,
        help_text="Optional category filter, matching ticket categories.")
    embedding = models.JSONField(
        help_text="Legacy normalised embedding vector retained during migration.")
    vector_embedding = VectorField(
        dimensions=1024, null=True, blank=True,
        help_text='Indexed-search vector; reads prefer this PostgreSQL representation.')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.document_name} #{self.chunk_index} (p. {self.page})"

    class Meta:
        ordering = ['document_name', 'chunk_index']
        unique_together = [('document_name', 'chunk_index')]
        verbose_name = 'Document Chunk'
        verbose_name_plural = 'Document Chunks'


class KnowledgeDocument(models.Model):
    """
    A PDF uploaded via Django admin to feed the RAG knowledge base. Saving it
    in admin extracts, chunks and embeds the file (tickets/rag.py) into
    DocumentChunk rows — that's what search_knowledge_base actually queries.
    """
    file = models.FileField(upload_to='kb_documents/', validators=[validate_pdf_upload])
    source_identifier = models.UUIDField(
        default=uuid.uuid4, unique=True, editable=False,
        help_text='Stable source identity retained across re-ingestion.')
    content_hash = models.CharField(max_length=64, blank=True, default='', editable=False)
    ingestion_status = models.CharField(
        max_length=16,
        choices=[('pending', 'Pending'), ('indexed', 'Indexed'),
                 ('empty', 'No text'), ('failed', 'Failed')],
        default='pending', editable=False, db_index=True)
    ingestion_error = models.TextField(blank=True, default='', editable=False)
    ingested_at = models.DateTimeField(null=True, blank=True, editable=False)
    is_active = models.BooleanField(
        default=True, db_index=True,
        help_text='Inactive policy versions are retained for audit but excluded from retrieval.')
    effective_from = models.DateTimeField(null=True, blank=True)
    effective_until = models.DateTimeField(null=True, blank=True)
    category = models.CharField(
        max_length=50, choices=Ticket.CATEGORY_CHOICES, null=True, blank=True,
        help_text="Optional category filter for retrieval.")
    chunk_count = models.PositiveIntegerField(default=0, editable=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.file.name.rsplit('/', 1)[-1]

    class Meta:
        ordering = ['-uploaded_at']
        verbose_name = 'Knowledge Document'
        verbose_name_plural = 'Knowledge Documents'


class TicketMessage(models.Model):
    """
    Follow-up message on a ticket, after the initial AI-triaged decision.
    A plain back-and-forth thread between the customer and staff — it does
    not re-run the agent or create a new DecisionLog.
    """
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name='messages')
    sender = models.ForeignKey(
        User, on_delete=models.SET_NULL, related_name='ticket_messages',
        null=True, blank=True)
    sender_username_snapshot = models.CharField(max_length=150, blank=True, default='')
    sender_role_snapshot = models.CharField(max_length=10, blank=True, default='customer')
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        sender = self.sender_username_snapshot or (self.sender.username if self.sender else 'deleted user')
        return f"Message on Ticket #{self.ticket_id} by {sender}"

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['ticket', 'created_at'], name='message_ticket_created_idx'),
        ]


class UserProfile(models.Model):
    """
    Extends the built-in User model with a role field.

    'customer' accounts are ticket submitters and self-register.
    'staff' and 'admin' accounts are support staff who take part in the
    human-in-the-loop triage queue; those are provisioned by an admin
    (via Django admin), not through self-service signup.
    """
    ROLE_CHOICES = [
        ('customer', 'Customer'),
        ('staff', 'Staff'),
        ('admin', 'Admin'),
    ]
    STAFF_ROLES = ('staff', 'admin')

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(
        max_length=10, choices=ROLE_CHOICES, default='customer')
    created_at = models.DateTimeField(auto_now_add=True)

    # Email verification, via a one-time code. Accounts created outside of
    # public self-signup (Django admin, shell) default to already-verified —
    # only the public /register/ flow needs the OTP round-trip.
    email_verified = models.BooleanField(default=True)
    # Keyed digest only; the six-digit value exists solely in the email.
    otp_code = models.CharField(max_length=64, null=True, blank=True)
    otp_expires_at = models.DateTimeField(null=True, blank=True)
    otp_last_sent_at = models.DateTimeField(null=True, blank=True)
    otp_failed_attempts = models.PositiveSmallIntegerField(default=0)

    @property
    def is_staff_role(self) -> bool:
        return self.role in self.STAFF_ROLES

    def otp_cooldown_remaining(self) -> int:
        if not self.otp_last_sent_at:
            return 0
        elapsed = timezone.now() - self.otp_last_sent_at
        remaining = OTP_RESEND_COOLDOWN - elapsed
        return max(0, int(remaining.total_seconds()))

    def generate_otp(self) -> str:
        code = _new_numeric_code()
        now = timezone.now()
        self.otp_code = _code_digest(self.user_id, code, 'tickets.signup-otp')
        self.otp_expires_at = now + OTP_LIFETIME
        self.otp_last_sent_at = now
        self.otp_failed_attempts = 0
        self.save(update_fields=[
            'otp_code', 'otp_expires_at', 'otp_last_sent_at', 'otp_failed_attempts'])
        return code

    def verify_otp(self, code: str) -> bool:
        if not self.otp_code or not self.otp_expires_at:
            return False
        if timezone.now() > self.otp_expires_at:
            return False
        if self.otp_failed_attempts >= MAX_CODE_ATTEMPTS:
            return False
        expected = _code_digest(self.user_id, code, 'tickets.signup-otp')
        if not constant_time_compare(self.otp_code, expected):
            self.otp_failed_attempts += 1
            if self.otp_failed_attempts >= MAX_CODE_ATTEMPTS:
                self.otp_code = None
                self.otp_expires_at = None
            self.save(update_fields=['otp_failed_attempts', 'otp_code', 'otp_expires_at'])
            return False
        self.email_verified = True
        self.otp_code = None
        self.otp_expires_at = None
        self.otp_failed_attempts = 0
        self.save(update_fields=[
            'email_verified', 'otp_code', 'otp_expires_at', 'otp_failed_attempts'])
        return True

    def __str__(self) -> str:
        return f"{self.user.username} - {self.role}"

    class Meta:
        verbose_name = 'User Profile'
        verbose_name_plural = 'User Profiles'


class PasswordResetCode(models.Model):
    """
    A one-time 6-digit code emailed to reset a password. Kept separate from
    UserProfile's signup-verification OTP fields — that flow also flips
    email_verified on success, which a password reset must never do.
    """
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='password_reset_codes')
    code = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, user) -> "PasswordResetCode":
        raw_code = _new_numeric_code()
        cls.objects.filter(user=user, used=False).update(used=True)
        instance = cls.objects.create(
            user=user,
            code=_code_digest(user.pk, raw_code, 'tickets.password-reset'),
            expires_at=timezone.now() + OTP_LIFETIME,
        )
        instance.raw_code = raw_code
        return instance

    def is_valid(self) -> bool:
        return (not self.used and self.failed_attempts < MAX_CODE_ATTEMPTS
                and timezone.now() <= self.expires_at)

    def verify(self, raw_code: str) -> bool:
        if not self.is_valid():
            return False
        expected = _code_digest(self.user_id, raw_code, 'tickets.password-reset')
        if constant_time_compare(self.code, expected):
            return True
        self.failed_attempts += 1
        if self.failed_attempts >= MAX_CODE_ATTEMPTS:
            self.used = True
        self.save(update_fields=['failed_attempts', 'used'])
        return False

    def __str__(self) -> str:
        return f"Reset code for {self.user.username} (used={self.used})"


class TokenFamily(models.Model):
    """
    Links a SimpleJWT OutstandingToken to the login session it descends from.

    `family_id` is generated once at login and carried forward onto each
    OutstandingToken created by a refresh-token rotation. If a refresh token
    is replayed after already being rotated (SimpleJWT's blacklist catches
    that on its own), every OutstandingToken sharing its family_id gets
    blacklisted too, not just the replayed one — see
    CookieTokenRefreshSerializer._revoke_family in tickets/serializers.py.
    """
    outstanding_token = models.OneToOneField(
        OutstandingToken, on_delete=models.CASCADE, related_name='family')
    family_id = models.UUIDField(default=uuid.uuid4, db_index=True)

    def __str__(self) -> str:
        return f"Family {self.family_id} ({self.outstanding_token.jti})"


class DecisionLog(models.Model):
    """
    Logs every decision made by the AI agent for audit trail.
    """
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name='decisions')
    agent_reasoning = models.TextField(
        help_text="Why the agent made this decision")
    proposed_action = models.TextField(
        help_text="What the agent suggests doing")
    reply_drafted = models.BooleanField(
        default=False,
        help_text=(
            "proposed_action is a reply drafted for the customer. When off it "
            "is an internal note (an escalation reason) and is never sent."
        )
    )
    human_decision = models.CharField(
        max_length=50,
        choices=[
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
            ('edited', 'Edited'),
        ],
        null=True,
        blank=True,
        help_text="What the human decided"
    )
    sources_used = models.JSONField(
        default=list,
        blank=True,
        help_text="KB articles or sources the agent cited"
    )
    edited_action = models.TextField(
        null=True,
        blank=True,
        help_text="Human-edited version of the proposed action, if edited"
    )
    triage_error = models.TextField(
        blank=True,
        default='',
        help_text=(
            "Why the agent run failed, if it did. Empty and no proposed_action "
            "means triage is still running; empty with a proposed_action means "
            "the row is ready for a human."
        )
    )
    decided_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the human made a decision on this item"
    )
    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, related_name='reviewed_decisions',
        null=True, blank=True,
        help_text='Support user who recorded the human decision.')
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def customer_reply(self):
        """The only text from this row a customer may see, or None."""
        if self.human_decision == 'edited':
            return self.edited_action
        if self.human_decision == 'approved' and self.reply_drafted:
            return self.proposed_action
        return None

    def __str__(self) -> str:
        return f"Decision for Ticket #{self.ticket.id}"

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Decision Log'
        verbose_name_plural = 'Decision Logs'
        indexes = [
            models.Index(fields=['human_decision', '-created_at'], name='decision_state_created_idx'),
            models.Index(fields=['ticket', '-created_at'], name='decision_ticket_created_idx'),
        ]


class CitationSnapshot(models.Model):
    """Immutable evidence shown to the model and retained for later review."""

    decision = models.ForeignKey(
        DecisionLog, on_delete=models.CASCADE, related_name='citation_snapshots')
    source_identifier = models.CharField(max_length=36)
    document_version = models.CharField(max_length=64)
    chunk_identifier = models.CharField(max_length=64)
    citation_id = models.CharField(max_length=80)
    title = models.CharField(max_length=512)
    excerpt = models.TextField()
    context_excerpt = models.TextField(
        help_text='Exact bounded evidence context supplied to generation.')
    page = models.PositiveIntegerField(null=True, blank=True)
    section = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['decision', 'chunk_identifier'],
                name='citation_decision_chunk_unique'),
        ]


class TriageJob(models.Model):
    """Durable, lease-based work item consumed by run_triage_worker."""

    STATE_CHOICES = [
        ('queued', 'Queued'),
        ('running', 'Running'),
        ('succeeded', 'Succeeded'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]

    decision = models.OneToOneField(
        DecisionLog, on_delete=models.CASCADE, related_name='triage_job')
    state = models.CharField(
        max_length=12, choices=STATE_CHOICES, default='queued', db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)
    available_at = models.DateTimeField(default=timezone.now, db_index=True)
    locked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    worker_id = models.CharField(max_length=100, blank=True, default='')
    last_error_code = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['available_at', 'id']
        indexes = [
            models.Index(fields=['state', 'available_at'], name='triage_job_ready_idx'),
        ]

    def __str__(self):
        return f'Triage job {self.pk} for decision {self.decision_id} ({self.state})'
