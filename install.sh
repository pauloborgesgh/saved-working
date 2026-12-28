#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXT_UUID="layout-bridge@local"
EXT_DST="$HOME/.local/share/gnome-shell/extensions/$EXT_UUID"
BIN_DIR="$HOME/.local/bin"
BIN_DST="$BIN_DIR/layouts"
INSTALL_SHARE="$HOME/.local/share/layout-saver"

MODE="link"
for arg in "$@"; do
    case "$arg" in
        --copy)
            MODE="copy"
            ;;
        --uninstall)
            MODE="uninstall"
            ;;
        -h|--help)
            echo "Uso: ./install.sh [--copy | --uninstall]"
            echo "  (padrão)     Cria links simbólicos a partir desta pasta"
            echo "  --copy       Copia os arquivos para ~/.local/share/layout-saver (útil se você apagar a pasta de Downloads)"
            echo "  --uninstall  Remove o comando e a extensão"
            exit 0
            ;;
        *)
            echo "Opção desconhecida: $arg" >&2
            exit 1
            ;;
    esac
done

if [ "$MODE" = "uninstall" ]; then
    echo "==> Removendo Layout Saver..."
    if command -v gnome-extensions >/dev/null 2>&1; then
        gnome-extensions disable "$EXT_UUID" >/dev/null 2>&1 || true
    fi
    rm -f "$BIN_DST"
    rm -rf "$EXT_DST" "$INSTALL_SHARE"
    echo "    [OK] Comando e extensão removidos. (Layouts salvos em ~/.config/layout-saver/ foram preservados.)"
    exit 0
fi

echo "==> Verificando pré-requisitos..."
if ! command -v python3 >/dev/null 2>&1; then
    echo "    [ERRO] python3 não encontrado. Instale com: sudo apt install python3" >&2
    exit 1
fi

if ! python3 -c "import gi; from gi.repository import Gio, GLib" >/dev/null 2>&1; then
    echo "    [ERRO] PyGObject (gi) não encontrado." >&2
    echo "    Instale no Ubuntu/Debian com: sudo apt install python3-gi gir1.2-glib-2.0" >&2
    exit 1
fi

if ! command -v gnome-shell >/dev/null 2>&1; then
    echo "    [AVISO] gnome-shell não detectado. Este utilitário foi feito para GNOME Shell (49/50)."
fi

echo "==> Instalando Layout Saver ($MODE)..."
mkdir -p "$BIN_DIR" "$(dirname "$EXT_DST")"

if [ "$MODE" = "copy" ]; then
    rm -rf "$INSTALL_SHARE"
    mkdir -p "$INSTALL_SHARE"
    cp -r "$PROJECT_DIR/layout_saver" "$PROJECT_DIR/extension" "$PROJECT_DIR/layouts" "$INSTALL_SHARE/"
    chmod +x "$INSTALL_SHARE/layouts"
    ln -sfn "$INSTALL_SHARE/layouts" "$BIN_DST"
    ln -sfn "$INSTALL_SHARE/extension" "$EXT_DST"
    echo "    [OK] Arquivos copiados para: $INSTALL_SHARE"
else
    chmod +x "$PROJECT_DIR/layouts" "$PROJECT_DIR/install.sh"
    ln -sfn "$PROJECT_DIR/layouts" "$BIN_DST"
    if [ -e "$EXT_DST" ] && [ ! -L "$EXT_DST" ]; then
        rm -rf "$EXT_DST"
    fi
    ln -sfn "$PROJECT_DIR/extension" "$EXT_DST"
fi

echo "    [OK] Comando instalado em: $BIN_DST"
echo "    [OK] Extensão vinculada em: $EXT_DST"

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
        echo ""
        echo "    [AVISO] $BIN_DIR não está no seu PATH atual."
        echo "    Adicione esta linha ao seu ~/.bashrc (ou ~/.zshrc) e reabra o terminal:"
        echo "      export PATH=\"\$HOME/.local/bin:\$PATH\""
        ;;
esac

echo "==> Verificando extensão no GNOME Shell..."
if command -v gnome-extensions >/dev/null 2>&1; then
    if gnome-extensions info "$EXT_UUID" >/dev/null 2>&1; then
        gnome-extensions enable "$EXT_UUID" >/dev/null 2>&1 || true
        echo "    [OK] Extensão '$EXT_UUID' habilitada."
    else
        echo "    [AÇÃO NECESSÁRIA] O GNOME Shell (Wayland) ainda não carregou '$EXT_UUID'."
        echo "    1. Encerre a sessão e entre novamente (logout/login) uma única vez."
        echo "    2. Depois rode: layouts status"
    fi
else
    echo "    [AVISO] Comando 'gnome-extensions' não encontrado."
fi

echo ""
echo "Instalação concluída! Use:"
echo "  layouts          # abre a interface interativa no terminal"
echo "  layouts status   # verifica extensão e monitores"
