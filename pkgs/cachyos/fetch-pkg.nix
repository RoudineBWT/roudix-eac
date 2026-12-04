# fetchurl for a CachyOS package with fallbacks: the main mirror drops old
# versions (rolling repo), so also try CachyOS's archive and a second mirror.
# Same idea as xddxdd/nix-cachyos-kernel's eac/default.nix.
fetchurl:
{ url, hash, ... }:
fetchurl {
  inherit hash;
  urls = [
    url
    "https://archive.cachyos.org/archive/cachyos/${baseNameOf url}"
    "https://nl.mirror.cx/cachyos/repo/x86_64/cachyos/${baseNameOf url}"
  ];
}
