{
  description = "HECwise: agentic RAG assistant for the course AI in Accounting, Control and Finance";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});

      # nixpkgs lags behind the Anthropic SDK; HECwise uses features from 2.20
      # (structured output_config, server-side fallbacks, web_search_20260318).
      overlay = final: prev: {
        anthropic = prev.anthropic.overridePythonAttrs (old: rec {
          version = "2.20.0";
          src = final.pkgs.fetchFromGitHub {
            owner = "anthropics";
            repo = "anthropic-sdk-python";
            tag = "v${version}";
            hash = "sha256-Sz/4hM60IGwEOeXm5y+atAFv8i6XC/sEpEu5ROlFAuc=";
          };
          doCheck = false;   # upstream's suite needs network mocks that drift between releases
        });
      };

      pythonFor = pkgs: pkgs.python3.override { packageOverrides = overlay; };

      pythonEnv = pkgs: (pythonFor pkgs).withPackages (ps: with ps; [
        # LLM and embeddings providers
        anthropic
        openai
        # PDF parsing, retrieval, text
        pymupdf
        pymupdf4llm
        numpy
        wordninja
        # configuration
        python-dotenv
        pyyaml
        # CLI
        rich
        prompt-toolkit
        # attachments (Word / Excel extraction)
        python-docx
        openpyxl
        # web application
        fastapi
        uvicorn
        python-multipart
        # tests (httpx backs FastAPI's TestClient)
        pytest
        httpx
      ]);
      # ------------------------------------------------------------------ docker image
      # nix build .#docker   (image: hecwise:latest)
      #
      # The repository (git-tracked files only: .env, data/ and knowledge_base/ can never be
      # baked in) is copied to /app. Everything that belongs to the deployment lives under ONE
      # volume, /data, reached through symlinks so the code keeps its usual relative paths:
      #   /app/.env                  -> /data/.env              settings and API keys (created from .env.example)
      #   /app/data                  -> /data/data              accounts, chats, index, attachments, RAGOps
      #   /app/knowledge_base        -> /data/knowledge_base    course PDFs (+ admin uploads)
      #   /app/config/documents.yaml -> /data/documents.yaml    eligibility manifest (edited by the admin UI)
      #   /app/outputs               -> /data/outputs           saved artifacts
      #   /app/eval/results          -> /data/eval-results      A/B/C evaluation results
      # The entrypoint creates what is missing on first start.
      linuxSystems = [ "x86_64-linux" "aarch64-linux" ];

      dockerImage = basePkgs:
        let
          # MuPDF links Tesseract, whose default data covers ~130 languages (~1 GB). HECwise never
          # OCRs (image-only pages go to Claude vision), so the image keeps English and French only.
          # This rebuilds mupdf/pymupdf once (not in the binary cache); the dev shell is unaffected.
          pkgs = basePkgs.extend (final: prev: {
            tesseract = prev.tesseract.override { enableLanguages = [ "eng" "fra" ]; };
          });
          # same ids as the owner of the volume folder on the host, so files stay yours (no chown needed)
          uid = "1000";
          gid = "100";
          entrypoint = pkgs.writeShellScript "hecwise-entrypoint" ''
            set -eu
            mkdir -p /data/data /data/knowledge_base /data/outputs /data/eval-results
            [ -e /data/documents.yaml ] || cp /app/config/documents.dist.yaml /data/documents.yaml
            if [ ! -e /data/.env ]; then
              install -m 600 /app/.env.example /data/.env
              echo "HECwise: created /data/.env from the template: fill in the API keys and settings, then restart." >&2
            fi
            exec "$@"
          '';
        in
        pkgs.dockerTools.buildLayeredImage {
          name = "hecwise";
          tag = "latest";
          contents = [
            (pythonEnv pkgs)
            pkgs.bashInteractive
            pkgs.coreutils
            pkgs.cacert                 # HTTPS to the Anthropic / OpenAI APIs
            pkgs.tzdata                 # TZ=Europe/Zurich (daily quotas reset at local midnight)
            pkgs.dockerTools.fakeNss    # /etc/passwd and /etc/group
          ];
          fakeRootCommands = ''
            mkdir -p tmp && chmod 1777 tmp
            cp -r ${self} app && chmod -R u+w app
            rm -rf app/data app/knowledge_base app/outputs app/eval/results
            mv app/config/documents.yaml app/config/documents.dist.yaml
            ln -s /data/.env app/.env
            ln -s /data/data app/data
            ln -s /data/knowledge_base app/knowledge_base
            ln -s /data/outputs app/outputs
            ln -s /data/eval-results app/eval/results
            ln -s /data/documents.yaml app/config/documents.yaml
            mkdir -p data
            chown -R ${uid}:${gid} app data
          '';
          config = {
            User = "${uid}:${gid}";
            WorkingDir = "/app";
            Entrypoint = [ "${entrypoint}" ];
            Cmd = [ "python" "-m" "hecwise" "web" "--host" "0.0.0.0" "--port" "8000" ];
            ExposedPorts."8000/tcp" = { };
            Volumes."/data" = { };
            Env = [
              "PATH=/bin"
              "HOME=/tmp"
              "PYTHONUNBUFFERED=1"
              "PYTHONDONTWRITEBYTECODE=1"
              "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
              "NIX_SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
              "TZDIR=${pkgs.tzdata}/share/zoneinfo"
            ];
            Healthcheck = {
              Test = [ "CMD" "python" "-c" "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/robots.txt')" ];
              Interval = 30000000000;   # 30 s, in nanoseconds
              Timeout = 5000000000;
              StartPeriod = 20000000000;
              Retries = 3;
            };
          };
        };
    in
    {
      packages = nixpkgs.lib.genAttrs linuxSystems (system: {
        docker = dockerImage nixpkgs.legacyPackages.${system};
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = [ (pythonEnv pkgs) pkgs.sqlite ];
          shellHook = ''
            [ -f .env ] || echo "HECwise: no .env yet. Copy .env.example to .env and add your API keys."
          '';
        };
      });

      formatter = forAllSystems (pkgs: pkgs.nixfmt);
    };
}
