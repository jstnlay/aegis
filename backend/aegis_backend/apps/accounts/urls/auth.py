from django.urls import path

from ..views import (
    LoginView,
    LogoutView,
    RequestActivationOTPView,
    TokenRefreshView,
    VerifyActivationOTPView,
)

app_name = "accounts-auth"

urlpatterns = [
    path("login/", LoginView.as_view(), name="token_obtain_pair"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("logout/", LogoutView.as_view(), name="logout"),
    # Closed, role-based activation. There is no public registration route:
    # a school-issued access code is the only way in without an administrator.
    path(
        "request-activation-otp/",
        RequestActivationOTPView.as_view(),
        name="request-activation-otp",
    ),
    path(
        "verify-activation-otp/",
        VerifyActivationOTPView.as_view(),
        name="verify-activation-otp",
    ),
]
