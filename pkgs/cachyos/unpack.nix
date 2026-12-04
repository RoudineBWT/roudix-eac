# Shell helper shared by the CachyOS derivations: extract an Arch package
# (`.pkg.tar.*`) whatever its compression, and say *what the file is* when it
# is not an archive. A mirror that has dropped an old file can answer with an
# HTML page instead of an error status; that page then has a valid hash (it
# was pinned as is) and `tar -I zstd` only reports "unsupported format".
''
  cachyos_extract() {
    local f="$1"; shift
    local magic
    magic=$(head -c 4 "$f" | od -An -tx1 | tr -d ' \n')
    case "$magic" in
      28b52ffd) tar -I zstd -xf "$f" "$@" ;;   # zstd
      fd377a58) tar -J -xf "$f" "$@" ;;        # xz
      1f8b*)    tar -z -xf "$f" "$@" ;;        # gzip
      *)
        echo "cachyos: $f is not a zstd/xz/gzip package (magic $magic)." >&2
        echo "cachyos: the pin is probably stale or the mirror returned an error page. First bytes:" >&2
        head -c 300 "$f" | tr -c '[:print:]\n' '.' >&2; echo >&2
        echo "cachyos: bump the pins (scripts/bump_cachyos.py / 'Bump CachyOS pins' workflow)." >&2
        return 1
        ;;
    esac
  }
''
