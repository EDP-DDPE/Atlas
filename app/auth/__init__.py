from functools import wraps
from flask import session, redirect, url_for, flash, abort, g
from flask_session.sqlalchemy import sqlalchemy

from app.models import Usuario, db

def get_usuario_logado():
    # cache no objeto g durante a request
    if hasattr(g, "_cached_user"):
        return g._cached_user

    if 'user' not in session:
        g._cached_user = None
        return None

    try:
        matricula = session['user']['preferred_username'].split('@')[0]

        usuario = (
            Usuario.query
            .filter_by(matricula=matricula)
            .first()
        )

        g._cached_user = usuario
        return usuario

    except Exception as e:
        print(f'Erro ao pegar usuario logado: {e}')
        g._cached_user = None
        return None


# def get_usuario_logado():
#     if 'user' not in session:
#         return None
#
#     try:
#
#         # Pega a parte antes do @ no email do Azure
#         matricula = session['user']['preferred_username'].split('@')[0]
#
#         usuario = Usuario.query.filter_by(matricula=matricula).first()
#     except Exception as e:
#         print(f'Erro ao pegar usuario logado: {e}')
#         flash(f'Erro ao pegar usuario logado: {e}')
#         return None
#
#     return usuario


def requires_permission(permission):
    """Decorator para checar permissões do usuário."""
    # Falha já na importação se o nome não for uma coluna de Usuario: um
    # 'excluir' digitado no lugar de 'deletar' bloqueava silenciosamente
    # todo mundo que não era admin.
    if permission not in Usuario.__table__.columns:
        raise ValueError(f"Permissão desconhecida em @requires_permission: {permission!r}")

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            usuario = g.user if hasattr(g, 'user') else get_usuario_logado()

            if not usuario:
                try:
                    flash(
                        f"Você não tem autorizações. Não encontrei a matrícula {session['user']['preferred_username'].split('@')[0]} na base de dados.",
                        "danger"
                    )
                    return redirect(url_for("auth.login"))
                except KeyError:
                    flash("Você não está logado.", "danger")
                    return redirect(url_for("auth.public"))

            # Bloqueio vem antes do admin: um admin bloqueado continuava com
            # acesso total.
            if usuario.bloqueado:
                return abort(403)

            if usuario.admin:
                return f(*args, **kwargs)

            if not getattr(usuario, permission, False):
                flash("Você não tem a autorização necessária.", "error")
                return redirect(url_for("main.home"))

            return f(*args, **kwargs)

            # usuario = get_usuario_logado()
            # if not usuario:
            #     try:
            #         flash(f"Você não tem autorizações. Não encontrei a matrícula {session['user']['preferred_username'].split('@')[0]} na base de dados.", "danger")
            #         return redirect(url_for("auth.login"))
            #     except KeyError as e:
            #         flash(
            #             f"Você não esta logado.",
            #             "danger")
            #         return redirect(url_for("auth.public"))
            #
            #
            # # Se for admin, libera tudo
            # if usuario.admin:
            #     return f(*args, **kwargs)
            #
            # if usuario.bloqueado:
            #     return abort(403)
            #
            # if not getattr(usuario, permission, False):
            #     flash(
            #         f"Você não tem a autorização necessária.",
            #         "error")
            #     return redirect(url_for("main.home"))
            #
            # return f(*args, **kwargs)
        return decorated_function
    return decorator