from contextlib import closing
import argparse
import getpass
import os
import sqlite3
from pathlib import Path

def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('command',choices=('migrate','serve','bootstrap-admin','backup','worker','import-ledger'))
    parser.add_argument('argument',nargs='?')
    parser.add_argument('--port',type=int,help='serve 포트 (기본값: 8000)')
    parser.add_argument('--admin',help='import-ledger 감사 이력에 사용할 관리자 이메일')
    parser.add_argument('--commit',action='store_true',help='import-ledger 이관 확정')
    args = parser.parse_args()
    if args.port is not None:
        if args.command != 'serve':
            parser.error('--port는 serve에서만 사용할 수 있습니다.')
        if not 1 <= args.port <= 65535:
            parser.error('--port는 1~65535 사이여야 합니다.')
    if args.command!='import-ledger' and (args.admin or args.commit):
        parser.error('--admin과 --commit은 import-ledger에서만 사용할 수 있습니다.')

    from .store import DATABASE, connect, encode, migrate, new_id, password_hash
    if args.command=='migrate':
        migrate()
    elif args.command=='serve':
        from .app import serve
        serve(port=args.port if args.port is not None else 8000)
    elif args.command=='worker':
        from .worker import run
        run()
    elif args.command=='import-ledger':
        from .common import Error
        from .legacy_import import import_ledger
        if not args.argument or not args.admin:
            parser.error('이관 JSON 경로와 --admin 이메일이 필요합니다.')
        try:
            with closing(connect()) as db:
                imported,skipped = import_ledger(db,Path(args.argument),args.admin,args.commit)
        except (Error,OSError,sqlite3.Error) as error:
            parser.exit(1,(str(error) if isinstance(error,Error) else '이관 파일 또는 데이터베이스를 확인하세요.')+'\n')
        action = '이관 완료' if args.commit else '미리보기'
        print(f'{action} · 신규 {imported}건 · 기존 {skipped}건')
    elif args.command=='backup':
        if not args.argument:
            parser.error('백업 파일 경로가 필요합니다.')
        path = Path(args.argument)
        if path.resolve()==DATABASE.resolve() or path.exists():
            parser.error('새 백업 파일 경로를 입력하세요.')
        path.touch(mode=0o600,exist_ok=False)
        try:
            with closing(connect()) as source, closing(sqlite3.connect(path)) as destination, destination:
                source.backup(destination)
                if destination.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                    raise RuntimeError('백업 무결성 검사 실패')
        except BaseException:
            path.unlink()
            raise
    else:
        from .accounts import user_values
        email = args.argument
        if not email:
            parser.error('관리자 이메일이 필요합니다.')
        password = getpass.getpass('초기 비밀번호 (12자 이상): ')
        if len(password)<12 or len(password)>256 or password!=getpass.getpass('비밀번호 확인: '):
            parser.error('비밀번호 길이 또는 확인 값이 올바르지 않습니다.')
        with closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM users WHERE status='ACTIVE' AND roles LIKE '%\"ADMIN\"%'").fetchone():
                parser.error('활성 관리자 계정이 이미 존재합니다.')
            values = user_values(db,{'email':email,'name':'시스템 관리자','roles':['ADMIN']})
            db.execute("INSERT INTO users VALUES(?,?,?,?,?,?,'ACTIVE',?)",(new_id(),*values,password_hash(password)))
        print('관리자 계정을 생성했습니다.')


if __name__=='__main__':
    main()
