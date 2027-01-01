# `wordpress-nix db sanitize` against a real MariaDB: a small network of sites is
# sanitized, and searched for the people who were in it.
{
  pkgs,
  checks,
  tools, # wordpress-nix-tools
}:
checks.script "sanitize"
  {
    tools = [
      pkgs.coreutils
      pkgs.mariadb
      (pkgs.python3.withPackages (ps: [
        ps.pytest
        tools
      ]))
    ];
  }
  ''
    mariadb-install-db --no-defaults --datadir="$PWD/data" \
      --auth-root-authentication-method=normal > install.log 2>&1 || { cat install.log >&2; exit 1; }
    mariadbd --no-defaults --datadir="$PWD/data" --socket="$PWD/s.sock" --skip-networking \
      --pid-file="$PWD/pid" > server.log 2>&1 &
    server=$!
    trap 'kill "$server"; wait "$server" || true' EXIT
    for _ in $(seq 1 120); do
      mariadb-admin --no-defaults -uroot -S "$PWD/s.sock" ping > /dev/null 2>&1 && break
      kill -0 "$server" || { cat server.log >&2; exit 1; }
      sleep 0.5
    done
    WORDPRESS_NIX_TEST_SOCKET="$PWD/s.sock" \
      python -m pytest -q -p no:cacheprovider ${./test_sanitize_db.py} 2>&1 | tee "$out"
  ''
