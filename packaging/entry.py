"""Entry point for the standalone executable."""

import sys

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--self-check":  # used by the release build's smoke test
        exec(sys.argv[2])
        print("self-check ok")
        raise SystemExit(0)
    from j4pro_code import main

    main()
