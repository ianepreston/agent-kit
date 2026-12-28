{
  description = "agent-kit development shell and checks";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          # Development tools for scripts/check. No shellHook: entering the
          # shell must not install git hooks or write into .git/.
          packages = [
            (pkgs.python3.withPackages (ps: [ ps.pyyaml ps.cel-python ]))
            pkgs.shellcheck
            pkgs.git
            pkgs.coreutils
            pkgs.bash
            pkgs.findutils
            pkgs.gnugrep
            pkgs.gnused
          ];
        };
      });
    };
}
