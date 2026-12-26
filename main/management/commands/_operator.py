from django.core.management.base import CommandError

from main.models import User


def administrator(username: str) -> User:
    user = User.objects.filter(username=username).first()
    if user is None or not user.can_administer:
        raise CommandError(f"{username} is not an active administrator.")
    return user
