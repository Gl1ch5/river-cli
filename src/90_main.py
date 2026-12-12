def main(argv=None):
    parser=argparse.ArgumentParser(description="River · Code Mode в одном файле. Выполняет код локально без песочницы: используй только доверенные проекты и провайдеры.")
    parser.add_argument("--version",action="version",version=VERSION)
    parser.add_argument("-C","--project",type=Path,default=Path.cwd(),help="рабочая директория")
    parser.add_argument("--plain",action="store_true",help="без ANSI")
    parser.add_argument("--details",action="store_true",help="команды и изменения в plain-режиме")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--demo",action="store_true",help="временная папка, без сети")
    group.add_argument("--ask",help="один запрос")
    group.add_argument("--command",help="одна /команда")
    group.add_argument("--connect",nargs=2,metavar=("NAME","BASE_URL"),help="запросить ключ без эха, сохранить в системном keyring")
    group.add_argument("--update",nargs=2,metavar=("FILE_OR_URL","SHA256"))
    args=parser.parse_args(argv)
    def emit(event):
        print(clean(event.title),flush=True)
        if event.detail and args.details:
            print(clean(event.detail),flush=True)
    if args.demo:
        demo(emit)
        return
    if args.update:
        print(replace_self(*args.update))
        return
    if not args.project.is_dir():
        raise Problem("Папка не существует.")
    session=Session(args.project,emit)
    if args.connect:
        if not sys.stdin.isatty():
            raise Problem("--connect требует терминал; в автоматизации используй переменную окружения.")
        key=getpass.getpass("Ключ: ")
        session.add(*args.connect,key=key,savekey=bool(key))
        print("Подключено. /models")
    elif args.command:
        if not args.command.startswith("/"):
            raise Problem("Используй --ask для задач, --command для /команд.")
        dispatch(session,args.command)
    elif args.ask:
        session.ask(args.ask)
    elif not args.plain and sys.stdin.isatty() and sys.stdout.isatty():
        Panel(args.project).run()
    else:
        if sys.stdin.isatty():
            print("River  /  /help · локальное выполнение без песочницы")
        while True:
            try:
                line=input("› " if sys.stdin.isatty() else "").strip()
                if line in ("/exit","/quit"):
                    return
                if line:
                    dispatch(session,line)
            except EOFError:
                return
            except (Problem,OSError,ValueError) as e:
                if not sys.stdin.isatty():
                    raise
                print(clean(str(e)),file=sys.stderr)

if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (Problem,OSError,ValueError,TypeError,KeyError,SyntaxError) as exc:
        print("River · "+clean(hide(str(exc))),file=sys.stderr)
        raise SystemExit(1)
