"""/auth: sign up, log in, who am I.

    POST /auth/register  {"email", "password"}             201 {"id", "email"}   409 if taken
    POST /auth/token     form: username=<email>&password=  200 {"access_token", ...}  401
    GET  /auth/me        Authorization: Bearer <token>      200 {"id", "email"}   401

Why is /auth/token a FORM and not JSON? It follows the OAuth2 "password flow" standard.
Standard tools (the Authorize button in /docs, API clients, other OAuth2 libraries)
know how to talk to it without reading our docs. `username` holds the email.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm

from expense_api.api.deps import Auth, CurrentUser
from expense_api.api.problems import CONFLICT, PROBLEM_RESPONSES, UNAUTHORIZED
from expense_api.schemas import Token, UserCreate, UserOut

router = APIRouter(prefix="/auth", tags=["auth"], responses=PROBLEM_RESPONSES)


@router.post("/register", status_code=status.HTTP_201_CREATED, responses=CONFLICT)
def register(body: UserCreate, auth: Auth) -> UserOut:
    return auth.register(body)


@router.post("/token", responses=UNAUTHORIZED)
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], auth: Auth) -> Token:
    token, expires_in = auth.login(form.username, form.password)
    return Token(access_token=token, expires_in=expires_in)


@router.get("/me", responses=UNAUTHORIZED)
def me(user: CurrentUser) -> UserOut:
    return UserOut(id=user.id, email=user.email)
