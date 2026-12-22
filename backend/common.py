from .store import encode, new_id, utc


class Error(Exception):
    def __init__(self, status, message, fields=None, commit=False):
        super().__init__(message)
        self.status = status
        self.fields = fields or {}
        self.commit = commit


def require(condition, message='필수 항목을 확인하세요.', status=422):
    if not condition:
        raise Error(status, message)


def exists(value):
    require(value is not None, '항목을 찾을 수 없습니다.', 404)
    return value


def text(body, key, limit=20000, required=True):
    value = body.get(key, '')
    require(isinstance(value, str) and len(value.strip()) <= limit and (not required or value.strip()),
            f'{key} 항목을 확인하세요.')
    return value.strip()


def audit(ctx, action, resource=None, actor=None):
    ctx.db.execute('INSERT INTO audit VALUES(?,?,?,?,?,?)', (
        new_id(), actor or (ctx.user['id'] if ctx.user else None), action, resource, utc(), ctx.correlation))


def page(ctx, items):
    try:
        number = int(ctx.query.get('page', '1'))
        size = int(ctx.query.get('page_size', '20'))
    except ValueError:
        raise Error(422, '페이지 번호를 확인하세요.') from None
    require(number >= 1 and 1 <= size <= 100, '페이지 범위를 확인하세요.')
    return {'items': items[(number-1)*size:number*size], 'total': len(items), 'page': number, 'page_size': size}
