#!/usr/bin/env python3
"""
Importação ÚNICA: copia os dados do PostgreSQL (Railway) para o SQLite local do Hydra Shop
e, opcionalmente, baixa os arquivos enviados (fotos, STL, PDFs...) do site publicado.

Uso (na pasta do projeto, depois de rodar o site novo ao menos uma vez para criar o banco):

  pip install psycopg2-binary
  python importar_do_railway.py --pg-url "postgresql://usuario:senha@host:porta/railway" \
      --site-url https://hydrashop-production.up.railway.app

ATENÇÃO: as tabelas do SQLite local são ESVAZIADAS antes da cópia (o Railway é a fonte da verdade).
Feche o site antes de rodar. Um backup do .db é feito automaticamente.
"""
import argparse, datetime as dt, decimal, os, shutil, sqlite3, sys, urllib.request, urllib.error
from urllib.parse import quote

try:
    import psycopg2
except ImportError:
    sys.exit("Falta o driver: pip install psycopg2-binary")

# Tabelas que contêm caminhos de arquivos enviados (coluna FilePath, relativa ao wwwroot)
TABELAS_COM_ARQUIVOS = ["ProjectPhotos", "ProjectRequirementFiles"]


def converter(v):
    """Converte valores do Postgres para algo que o EF Core (SQLite) lê de volta."""
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(dt.timezone.utc).replace(tzinfo=None)
        return v.strftime("%Y-%m-%d %H:%M:%S.%f")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d 00:00:00")
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, (bytes, memoryview)):
        return bytes(v)
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pg-url", required=True, help="URL pública do Postgres no Railway")
    ap.add_argument("--sqlite", default=os.path.join("App_Data", "hydrashop.db"))
    ap.add_argument("--wwwroot", default="wwwroot")
    ap.add_argument("--site-url", help="Se informado, baixa os arquivos enviados deste site")
    args = ap.parse_args()

    if not os.path.exists(args.sqlite):
        sys.exit(f"Não achei {args.sqlite}. Rode o site novo uma vez (ele cria o banco) e feche.")

    backup = args.sqlite + ".antes-da-importacao"
    shutil.copy2(args.sqlite, backup)
    print(f"Backup do banco local: {backup}")

    pg = psycopg2.connect(args.pg_url)
    pgc = pg.cursor()
    lite = sqlite3.connect(args.sqlite)
    lite.execute("PRAGMA foreign_keys = OFF")

    tabelas = [r[0] for r in lite.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "AND name <> '__EFMigrationsHistory'")]

    total = 0
    for t in tabelas:
        pgc.execute("SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=%s", (t,))
        if not pgc.fetchone():
            print(f"  - {t}: não existe no Postgres, ignorada")
            continue
        pgc.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s", (t,))
        cols_pg = {r[0] for r in pgc.fetchall()}
        cols_lite = [r[1] for r in lite.execute(f'PRAGMA table_info("{t}")')]
        cols = [c for c in cols_lite if c in cols_pg]
        ignoradas = [c for c in cols_lite if c not in cols_pg]
        if ignoradas:
            print(f"    (colunas só no SQLite, ficarão vazias/padrão: {', '.join(ignoradas)})")

        pgc.execute(f'SELECT {", ".join(chr(34)+c+chr(34) for c in cols)} FROM "{t}"')
        linhas = [tuple(converter(v) for v in row) for row in pgc.fetchall()]

        lite.execute(f'DELETE FROM "{t}"')
        if linhas:
            ph = ", ".join("?" for _ in cols)
            lite.executemany(
                f'INSERT INTO "{t}" ({", ".join(chr(34)+c+chr(34) for c in cols)}) VALUES ({ph})', linhas)
        print(f"  - {t}: {len(linhas)} linha(s)")
        total += len(linhas)

    lite.commit()

    # Confere integridade das chaves estrangeiras
    problemas = lite.execute("PRAGMA foreign_key_check").fetchall()
    if problemas:
        print(f"AVISO: {len(problemas)} linha(s) com chave estrangeira quebrada (ex.: {problemas[0]})")

    # Arquivos enviados
    if args.site_url:
        base = args.site_url.rstrip("/")
        ok = falhas = existentes = 0
        for t in TABELAS_COM_ARQUIVOS:
            if t not in tabelas:
                continue
            for (caminho,) in lite.execute(f'SELECT "FilePath" FROM "{t}"').fetchall():
                if not caminho:
                    continue
                destino = os.path.join(args.wwwroot, caminho.lstrip("/").replace("/", os.sep))
                if os.path.exists(destino):
                    existentes += 1
                    continue
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                try:
                    urllib.request.urlretrieve(base + quote(caminho), destino)
                    ok += 1
                except (urllib.error.URLError, OSError) as e:
                    falhas += 1
                    print(f"    falhou: {caminho} ({e})")
        print(f"Arquivos: {ok} baixados, {existentes} já existiam, {falhas} falharam")

    lite.close()
    pg.close()
    print(f"Pronto: {total} linhas importadas.")


if __name__ == "__main__":
    main()