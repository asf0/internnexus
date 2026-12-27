"""Authentication service for business logic."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, status
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.jwt import create_access_token
from app.infra.config import get_settings
from app.infra.db import get_db
from app.models import Account, MCPApiKey, PasswordHistory, Session, User
from app.repositories.account import AccountRepository
from app.repositories.user import UserRepository


class AuthService:
    """Service for authentication business logic."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.user_repo = UserRepository(session)
        self.account_repo = AccountRepository(session)

    async def _issue_session(self, user: User) -> str:
        """Create a JWT and its authoritative session in the current transaction."""
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=get_settings().jwt_expiration_hours)
        jti = str(uuid4())

        await self.session.execute(
            delete(Session).where(Session.user_id == user.id, Session.expires_at <= now)
        )
        self.session.add(
            Session(
                user_id=user.id,
                jti=jti,
                expires_at=expires_at,
            )
        )
        return create_access_token(
            data={"sub": str(user.id), "email": user.email},
            jti=jti,
            issued_at=now,
            expires_at=expires_at,
        )

    async def revoke_all_sessions(self, user_id: UUID) -> None:
        """Revoke every active login for a user in the current transaction."""
        await self.session.execute(delete(Session).where(Session.user_id == user_id))

    async def logout(self, authoritative_session: Session) -> None:
        """Revoke exactly the session backing the presented bearer token."""
        await self.session.delete(authoritative_session)
        await self.session.commit()

    async def _find_oauth_user(
        self, provider: str, provider_account_id: str, email: str
    ) -> tuple[User | None, bool]:
        """Find the user for a verified provider identity.

        The provider account id is the stable identity, so it is checked first;
        a changed provider email must not look like a new user. Only then does
        the (case-insensitive) email decide. Returns (user, matched_by_account).
        """
        account = await self.account_repo.get_by_provider_account_id(provider, provider_account_id)
        if account is not None:
            user = await self.user_repo.get_by_id(account.user_id)
            if user is not None:
                return user, True
        return await self.user_repo.get_by_email_ci(email), False

    async def _create_oauth_user(
        self,
        provider: str,
        provider_account_id: str,
        email: str,
        name: str | None,
        picture: str | None,
    ) -> User | None:
        """Create a user and its OAuth account; None if a concurrent sign-in won the race."""
        try:
            async with self.session.begin_nested():
                user = await self.user_repo.create_user(
                    email=email,
                    name=name,
                    image=picture,
                    email_verified=True,
                )
                await self.account_repo.create_oauth_account(
                    user_id=user.id,
                    provider=provider,
                    provider_account_id=provider_account_id,
                )
            return user
        except IntegrityError:
            return None

    async def handle_oauth_callback(
        self,
        provider: str,
        provider_account_id: str,
        email: str,
        name: str | None = None,
        picture: str | None = None,
    ) -> tuple[User, str]:
        """Handle OAuth callback and create/update user.

        Returns:
            Tuple of (User, access_token)
        """
        user, by_account = await self._find_oauth_user(provider, provider_account_id, email)

        if user is None:
            user = await self._create_oauth_user(provider, provider_account_id, email, name, picture)
            if user is None:
                # A concurrent first sign-in inserted the same email/account;
                # the savepoint rolled ours back, so re-read what won.
                user, by_account = await self._find_oauth_user(provider, provider_account_id, email)
                if user is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={"message": "Could not complete sign-in. Please try again."},
                    )
            else:
                by_account = True  # fresh user and account: nothing left to link

        if user.is_deleted:
            # Deactivated by an admin (or deleted). Issuing a session here made
            # sign-in look successful and then fail on the first request.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "account_deactivated", "message": "This account has been deactivated."},
            )

        if not by_account:
            # Already linked means a concurrent callback for this same identity
            # committed between our two lookups: a normal sign-in, not a link.
            existing_account = await self.account_repo.get_by_provider(
                user.id, provider, provider_account_id
            )
            if (
                existing_account is None
                and user.email_verified
                and await self.account_repo.get_oauth_providers(user.id)
            ):
                # The address belongs to an account that signs in with a
                # different provider identity. An address reported by a provider proves control of
                # it there and now, not ownership of whichever account holds it
                # here: recycled work addresses and stale profiles made silent
                # linking an account takeover. The user signs in the way they
                # originally did. (A verified account with no provider at all,
                # left over from password sign-in, has no other way in and is
                # still linked below.)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "account_exists_other_provider",
                        "message": (
                            "An account with this email already exists. "
                            "Sign in with the provider you used originally."
                        ),
                    },
                )
            if not user.email_verified:
                # The email is now proven by the OAuth provider. Anyone who
                # pre-registered it with a password (unverified) must not keep
                # access, so the OAuth login claims the account.
                user.hashed_password = None
                user.password_changed_at = None
                user.email_verified = True
                await self.session.execute(
                    delete(Account).where(
                        Account.user_id == user.id, Account.provider == "credentials"
                    )
                )
                await self.session.execute(
                    delete(PasswordHistory).where(PasswordHistory.user_id == user.id)
                )
                await self.revoke_all_sessions(user.id)
                await self.session.execute(delete(MCPApiKey).where(MCPApiKey.user_id == user.id))

            if not existing_account:
                try:
                    async with self.session.begin_nested():
                        await self.account_repo.create_oauth_account(
                            user_id=user.id,
                            provider=provider,
                            provider_account_id=provider_account_id,
                        )
                except IntegrityError:
                    # A concurrent sign-in may have linked the same provider
                    # account first; verify it actually belongs to `user`
                    # before issuing a session.
                    linked = await self.account_repo.get_by_provider(
                        user.id, provider, provider_account_id
                    )
                    if linked is None:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail={"message": "Could not complete sign-in. Please try again."},
                        )
                    await self.session.refresh(user)
        elif user.email.lower() != email.lower():
            # The provider reports a new primary email for a known account.
            # Follow it only when no other user already owns that address.
            if await self.user_repo.get_by_email_ci(email) is None:
                try:
                    async with self.session.begin_nested():
                        user.email = email
                        await self.session.flush()
                except IntegrityError:
                    # Lost a race for the address; keep the old one. Rolling
                    # back the savepoint expired `user`, so reload it before
                    # the reads below (a lazy load here is MissingGreenlet).
                    await self.session.refresh(user)

        if name and not user.name:
            user.name = name
        if picture and not user.image:
            user.image = picture

        jwt_token = await self._issue_session(user)
        await self.session.commit()
        await self.user_repo.refresh(user)

        return user, jwt_token


def get_auth_service(db: AsyncSession = Depends(get_db)) -> AuthService:
    """Dependency to get AuthService instance."""
    return AuthService(db)
