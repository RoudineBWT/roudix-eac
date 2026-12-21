# Fetch a CachyOS package, trying the mirrors until one serves the pinned file.
# Not `fetchurl`: it stops at the first URL that answers, and CachyOS's main
# mirror answers a dropped file with a placeholder HTML page and status 200, so
# the fallbacks were never tried (the build failed with a bogus hash mismatch;
# don't pin the "got" hash, it is the hash of that page).
{
  lib,
  stdenvNoCC,
  curl,
  cacert,
  openssl,
}:
{ url, hash, ... }:
stdenvNoCC.mkDerivation {
  name = baseNameOf url;
  urls = [
    url
    "https://archive.cachyos.org/archive/cachyos/${baseNameOf url}"
    "https://nl.mirror.cx/cachyos/repo/x86_64/cachyos/${baseNameOf url}"
  ];

  nativeBuildInputs = [
    curl
    openssl
  ];
  SSL_CERT_FILE = "${cacert}/etc/ssl/certs/ca-bundle.crt";

  outputHash = hash;
  outputHashMode = "flat";
  impureEnvVars = lib.fetchers.proxyImpureEnvVars;
  preferLocalBuild = true;

  buildCommand = ''
    for u in $urls; do
      echo "trying $u"
      curl --fail --location --retry 3 --user-agent "eacnix-pins/1.0" -o file "$u" || continue
      got="sha256-$(openssl dgst -sha256 -binary file | base64 -w0)"
      if [ "$got" = "$outputHash" ]; then
        cp file $out
        exit 0
      fi
      echo "not the pinned file ($got), trying the next mirror" >&2
    done
    echo "cachyos: no mirror has the pinned ${baseNameOf url}: bump the pins" >&2
    echo "cachyos: ('Bump CachyOS pins' workflow, or scripts/bump_cachyos.py)." >&2
    exit 1
  '';
}
