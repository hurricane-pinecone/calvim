import sys

from . import __version__


def main() -> int:
    args = sys.argv[1:]
    if not args:
        from .app import run
        run()
        return 0
    if args[0] == "notify":
        from .notify import main as notify_main
        return notify_main([])
    if args[0] == "notifications":
        from .notify import main as notify_main
        return notify_main(args[1:])
    if args[0] in ("--version", "-V"):
        print(f"calvim {__version__}")
        return 0
    print("usage: calvim [notifications on|off|status | notify | --version]")
    return 0 if args[0] in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    sys.exit(main())
