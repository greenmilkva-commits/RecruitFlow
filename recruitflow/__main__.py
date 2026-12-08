import argparse
import logging

import uvicorn

from recruitflow.config import Settings
from recruitflow.web import create_app


def main():
    parser=argparse.ArgumentParser(description="RecruitFlow — локальная CRM для рекрутера")
    parser.add_argument("--demo",action="store_true",help="Отдельная база с вымышленными данными")
    parser.add_argument("--telegram",action="store_true",help="Явно разрешить подключение к Telegram")
    parser.add_argument("--telegram-demo",action="store_true",help="Telegram: публичное демо с подстановкой вымышленных анкет")
    parser.add_argument("--host",default="127.0.0.1",choices=["127.0.0.1","0.0.0.0"])
    parser.add_argument("--port",type=int,default=8000)
    args=parser.parse_args()
    try:
        settings=Settings.load(args.demo,args.telegram,args.telegram_demo)
        app=create_app(settings)
    except Exception as exc:
        print(f"Ошибка настройки ({type(exc).__name__}). Проверьте .env и права на каталог данных.")
        return 1
    print(f"RecruitFlow: http://127.0.0.1:{args.port}")
    print("Режим: " + ("TELEGRAM ДЕМО — публичный доступ, только синтетические карточки" if args.telegram_demo else "ДЕМО — только вымышленные данные" if args.demo else "рабочий"))
    if not args.demo:
        print(f"Пароль локального доступа находится в файле: {settings.session_dir / 'access-password.txt'}")
    # Do not log URL queries, request payloads or unfiltered exception tracebacks.
    logging.getLogger("telethon").handlers=[logging.NullHandler()]
    logging.getLogger("telethon").propagate=False
    uvicorn.run(app,host=args.host,port=args.port,access_log=False,log_level="critical")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
