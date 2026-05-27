"""Auth + user-management views."""
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken, TokenError
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import User, UserRole
from .permissions import IsAdmin, IsSelfOrAdmin
from .serializers import (
    SignupSerializer,
    UserSerializer,
    AdminUserCreateSerializer,
    AdminUserUpdateSerializer,
    CustomTokenObtainPairSerializer,
)


# ─── Auth ───────────────────────────────────────────────────────────────────

class SignupView(generics.CreateAPIView):
    """POST /api/auth/signup/ — public."""
    permission_classes = [AllowAny]
    serializer_class = SignupSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(
            {'message': 'Account created. Please sign in.',
             'user': UserSerializer(user).data},
            status=status.HTTP_201_CREATED,
        )


class SigninView(TokenObtainPairView):
    """POST /api/auth/signin/ — public. Returns {access, refresh, user}."""
    permission_classes = [AllowAny]
    serializer_class = CustomTokenObtainPairSerializer


class LogoutView(APIView):
    """POST /api/auth/logout/ — body: {refresh}. Blacklists the refresh token."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        refresh = request.data.get('refresh')
        if not refresh:
            return Response({'detail': 'refresh token required'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            token = RefreshToken(refresh)
            token.blacklist()
        except TokenError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'detail': 'logged out'}, status=status.HTTP_205_RESET_CONTENT)


class CurrentUserView(generics.RetrieveAPIView):
    """GET /api/auth/me/ — returns the authenticated user."""
    permission_classes = [IsAuthenticated]
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


class MyStatsView(APIView):
    """GET /api/auth/my-stats/ — counts + send-success metrics for the dashboard.

    Returns:
      {
        counts: { campaigns, templates, senders },
        send_stats: { total, sent, failed, bounced, success_rate, failure_rate },
        latest: {
          sender:    {id, label, email_address, smtp_host, smtp_port, verified}  | null,
          template:  {id, name, created_at}                                       | null,
          campaign:  {id, campaign_name, status, email_count, created_at}         | null,
        }
      }

    Scoped to the authenticated user (admins see system-wide).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Local imports to keep accounts/ free of campaigns/ at module load.
        from campaigns.models import EmailSender, EmailTemplate
        from campaigns.clickhouse_models import EmailCampaignCH, EmailMessageOutCH

        u = request.user
        scope_owner = None if u.is_admin else u.id

        # Postgres counts (queryset scoped per role)
        template_qs = EmailTemplate.objects.all() if u.is_admin else EmailTemplate.objects.filter(owner=u)
        sender_qs   = EmailSender.objects.all()   if u.is_admin else EmailSender.objects.filter(owner=u)

        # Campaign count from ClickHouse
        campaign_filters = {} if u.is_admin else {'owner_id': u.id}
        campaign_count = EmailCampaignCH.count(filters=campaign_filters)

        # Send aggregates
        s = EmailMessageOutCH.stats_by_owner(scope_owner)
        total = s.get('total', 0)
        sent = s.get('sent', 0)
        failed = s.get('failed', 0) + s.get('bounced', 0)
        success_rate = round(100 * sent / total, 1) if total else None
        failure_rate = round(100 * failed / total, 1) if total else None

        # Latest sample of each — for Quick Start tile mocks
        latest_sender = sender_qs.order_by('-created_at').first()
        latest_template = template_qs.order_by('-created_at').first()
        latest_campaign_list = EmailCampaignCH.list(
            filters=campaign_filters, limit=1, offset=0, order_by='created_at DESC'
        )
        latest_campaign = latest_campaign_list[0] if latest_campaign_list else None

        return Response({
            'counts': {
                'campaigns': campaign_count,
                'templates': template_qs.count(),
                'senders':   sender_qs.count(),
            },
            'send_stats': {
                'total': total,
                'sent': sent,
                'failed': failed,
                'success_rate': success_rate,
                'failure_rate': failure_rate,
            },
            'latest': {
                'sender': {
                    'id':            latest_sender.id,
                    'label':         latest_sender.label,
                    'email_address': latest_sender.email_address,
                    'smtp_host':     latest_sender.smtp_host,
                    'smtp_port':     latest_sender.smtp_port,
                    'provider':      latest_sender.provider,
                    'verified':      latest_sender.verified,
                } if latest_sender else None,
                'template': {
                    'id':         latest_template.id,
                    'name':       latest_template.name,
                    'created_at': latest_template.created_at.isoformat() if latest_template.created_at else None,
                } if latest_template else None,
                'campaign': {
                    'id':            str(latest_campaign.get('id') or latest_campaign.get('campaign_id')),
                    'campaign_name': latest_campaign.get('campaign_name'),
                    'status':        latest_campaign.get('status'),
                    'email_count':   latest_campaign.get('email_count') or 0,
                    'created_at':    latest_campaign.get('created_at'),
                } if latest_campaign else None,
            },
        })


# ─── Admin: user management ─────────────────────────────────────────────────

class UserViewSet(viewsets.ModelViewSet):
    """Admin CRUD on users. Non-admin can only view/update their own row."""
    queryset = User.objects.all().order_by('-created_at')

    def get_permissions(self):
        if self.action in ('list', 'create', 'destroy', 'activate', 'deactivate', 'set_role'):
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated(), IsSelfOrAdmin()]

    def get_serializer_class(self):
        if self.action == 'create':
            return AdminUserCreateSerializer
        if self.action in ('update', 'partial_update'):
            return AdminUserUpdateSerializer
        return UserSerializer

    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        u = self.get_object()
        u.is_active = True
        u.save(update_fields=['is_active'])
        return Response(UserSerializer(u).data)

    @action(detail=True, methods=['post'])
    def deactivate(self, request, pk=None):
        u = self.get_object()
        u.is_active = False
        u.save(update_fields=['is_active'])
        return Response(UserSerializer(u).data)

    @action(detail=True, methods=['post'], url_path='set-role')
    def set_role(self, request, pk=None):
        u = self.get_object()
        role = request.data.get('role')
        if role not in dict(UserRole.choices):
            return Response({'role': 'must be admin or user'},
                            status=status.HTTP_400_BAD_REQUEST)
        u.role = role
        u.save(update_fields=['role'])
        return Response(UserSerializer(u).data)
