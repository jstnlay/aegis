"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()

# Started here rather than in an app's ready(): this module is imported by the
# server and by nothing else, so the keepalive thread cannot follow `migrate`,
# a test run or a shell command out of the process. It is a no-op unless the
# deployment asks for it (CMS_KEEPALIVE_ENABLED).
from apps.cms.keepalive import start_keepalive  # noqa: E402

start_keepalive()
