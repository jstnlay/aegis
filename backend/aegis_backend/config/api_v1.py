"""
API v1 URL configuration.

All versioned endpoints are routed through here.
"""

from django.urls import path, include

from apps.accounts.views import (
    BulkStudentCodeDownloadView,
    BulkStudentInviteEmailView,
    ParentAcceptInviteView,
    RoleAccessCodeDetailView,
    RoleAccessCodeListCreateView,
    RoleAccessCodeRevokeView,
    StudentInviteParentView,
    UserCreateView,
)
from core.health import health, ready

urlpatterns = [
    # Probes first: they are the endpoints a load balancer and an
    # orchestrator call, and they must answer without a token.
    path("health/", health, name="health"),
    path("ready/", ready, name="ready"),
    path("auth/", include("apps.accounts.urls.auth")),
    path("accounts/", include("apps.accounts.urls.accounts")),
    # Administrator provisioning and the closed-registration controls.
    # `admin/users/` is the stable path the deployment guide names; it is the
    # same administrator-only create view as accounts/users/create/.
    path("admin/users/", UserCreateView.as_view(), name="admin-user-create"),
    path(
        "admin/role-access-codes/",
        RoleAccessCodeListCreateView.as_view(),
        name="admin-role-access-code-list",
    ),
    path(
        "admin/role-access-codes/<uuid:pk>/",
        RoleAccessCodeDetailView.as_view(),
        name="admin-role-access-code-detail",
    ),
    path(
        "admin/role-access-codes/<uuid:pk>/revoke/",
        RoleAccessCodeRevokeView.as_view(),
        name="admin-role-access-code-revoke",
    ),
    # Bulk onboarding for a term's imported students: mail the set-password
    # link, or hand out one code per student as a downloadable file.
    path(
        "admin/student-invites/email/",
        BulkStudentInviteEmailView.as_view(),
        name="admin-student-invite-email",
    ),
    path(
        "admin/student-invites/codes/",
        BulkStudentCodeDownloadView.as_view(),
        name="admin-student-invite-codes",
    ),
    # Parent invitations: the student issues one directly; the parent accepts
    # at the path the email names.
    path(
        "student/invite-parent/",
        StudentInviteParentView.as_view(),
        name="student-invite-parent",
    ),
    path(
        "parent/accept-invite/",
        ParentAcceptInviteView.as_view(),
        name="parent-accept-invite",
    ),
    path("academics/", include("apps.academics.urls.academics")),
    path("attendance/", include("apps.attendance.urls.attendance")),
    path("guidance/", include("apps.guidance.urls.guidance")),
    path("notifications/", include("apps.notifications.urls")),
    path("assessments/", include("apps.assessments.urls")),
    # CMS read-through proxy (Phase 7): content lives in Strapi,
    # access rules stay in Django.
    path("cms/", include("apps.cms.urls")),
    # Data import (Phase 8): /data-import/jobs/ exposed by the app router.
    path("data-import/", include("apps.data_import.urls")),
    # Analytics (Phase 9): /analytics/ role-controlled aggregation API.
    path("analytics/", include("apps.analytics.urls")),
    # Recommendations: the read/write surface for ai_engine/recommender.py.
    path("recommendations/", include("apps.recommendations.urls")),
    # Chatbot (Phase 9): /chatbot/ deterministic service boundary.
    path("chatbot/", include("apps.chatbot.urls")),
    # Audit (Phase 10.10): /audit/logs/ read-only administrator API.
    path("audit/", include("apps.audit.urls")),
    # Portfolio: student-authored showcase entries (text + optional link).
    path("portfolio/", include("apps.portfolio.urls")),
]
