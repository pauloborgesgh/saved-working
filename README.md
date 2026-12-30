# Layout Saver (`layouts`)

<p align="center">
  <img src="https://raw.githubusercontent.com/pauloborgesgh/saved-working/main/image_layout.png" alt="Layout Saver — janelas organizadas em múltiplos monitores" width="85%">
</p>

Utilitário de terminal para gravar, listar em menu interativo (TUI) e restaurar aplicativos e posições em múltiplos monitores no **Linux (GNOME Shell 49/50, Wayland ou X11)** e no **Windows** (backend nativo via `user32`).

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![GNOME](https://img.shields.io/badge/GNOME-49%2F50-orange)

## 📋 Índice

- [Funcionalidades](#funcionalidades)
- [Requisitos](#requisitos)
- [Instalação](#instalação)
- [Uso](#uso)
- [Interface TUI](#interface-tui)
- [Solução de Problemas](#solução-de-problemas)
- [Desenvolvimento](#desenvolvimento)
- [Desinstalação](#desinstalação)

## ✨ Funcionalidades

- Salvar posições de janelas em múltiplos monitores
- Restaurar layouts automaticamente (reposiciona janelas abertas e lança apps que faltam)
- Interface interativa no terminal (TUI) para gerenciar layouts
- Mapa visual ASCII dos monitores e janelas (`layouts map` ou tecla `m` no TUI)
- Restauração automática no login (`layouts autostart`)
- Notificação desktop ao concluir a restauração
- Exportar/importar layouts em JSON (`export`/`import`)
- `--close-others` para fechar janelas fora do layout ao restaurar
- `layouts auto`: escolhe o layout certo conforme os monitores conectados
- `layouts doctor`: diagnóstico completo do ambiente
- Autostart com modo `auto` e opção `--close-others`
- Suporte a GNOME Shell 49/50 em Wayland e X11
- Extensão local para D-Bus bridge (sem dependências externas)
- Filtro por aplicativo/título ao adicionar janelas
- Comandos manuais para apps específicos (com monitor, maximizado, etc.)

## 📦 Requisitos

- **Sistema**: Linux com GNOME Shell 49 ou 50
- **Python**: 3.10 ou superior
- **PyGObject**: `python3-gi` (já instalado por padrão no Ubuntu Desktop)

### Instalar dependências manualmente (Ubuntu/Debian)

```bash
sudo apt install python3 python3-gi gir1.2-glib-2.0
```

### Windows

No Windows o gerenciamento de janelas usa um backend nativo via `user32.dll`
(`ctypes`, **sem dependências extras**): listar monitores/janelas, reposicionar,
maximizar, minimizar, fechar e trazer para frente funcionam da mesma forma.
Não é necessária nenhuma extensão — o `layouts` funciona direto.

```powershell
pip install .
# TUI opcional (recomendado):
pip install windows-curses
```

Limitações do backend Windows: nomes de monitores são os dispositivos de vídeo
(`DISPLAY1`, `DISPLAY2`...), workspaces Virtuais do Windows não são detectados
(tudo é tratado como workspace 0) e não há notificações desktop. O autostart usa
a pasta **Startup** do usuário (`%APPDATA%\...\Startup\layout-saver-restore.bat`).
Os layouts ficam em `%APPDATA%\layout-saver\layouts.json`.

### macOS e outros

Fora do Linux e do Windows, apenas os comandos de armazenamento funcionam
(`export`, `import`, `map`, `list`); `layouts doctor` avisa sobre a plataforma.

## 🚀 Instalação

### Método 1: Instalação com links (recomendado para desenvolvimento)

Se você clonou o repositório e pretende manter a pasta:

```bash
cd layout-saver
./install.sh
```

### Método 2: Instalação com cópia (recomendado para uso final)

Se você baixou como `.zip` na pasta `Downloads` e pretende apagar a fonte:

```bash
cd layout-saver
./install.sh --copy
```

### Primeira vez no Wayland

O GNOME Shell em Wayland bloqueia ferramentas como `wmctrl`/`xdotool`. Este projeto instala uma pequena extensão local (`layout-bridge@local`) que expõe apenas `org.local.LayoutBridge` na sua sessão D-Bus.

**Após rodar `./install.sh`:**

1. **Faça logout e login uma única vez** para o GNOME reconhecer a extensão
2. Execute `layouts status` para verificar se tudo está funcionando

Se o comando `layouts` não for encontrado, adicione `~/.local/bin` ao seu `PATH`:

```bash
# Adicione ao ~/.bashrc ou ~/.zshrc
export PATH="$HOME/.local/bin:$PATH"

# Reabra o terminal ou execute:
source ~/.bashrc
```

## 📖 Uso

### Comandos básicos

```bash
layouts                                # Abre o menu interativo (TUI)
layouts status                         # Verifica extensão e monitores
layouts current                        # Lista janelas abertas agora
layouts save "Trabalho"                # Salva todas as janelas atuais
layouts restore "Trabalho"             # Restaura o layout
layouts list                           # Lista perfis salvos e apps
```

### Comandos avançados

```bash
# Adiciona janelas abertas a um layout existente
layouts add "Trabalho"

# Adiciona filtrando por app/título
layouts add "Trabalho" --app Chrome

# Adiciona manualmente um app com comando específico
layouts add-cmd "Trabalho" \
  --name "VS Code" \
  --cmd "code ." \
  --monitor HDMI-1 \
  --maximized

# Restaura sempre abrindo novas instâncias
layouts restore "Trabalho" --always-launch

# Fecha janelas abertas que NÃO estão no layout
layouts restore "Trabalho" --close-others

# Detecta o setup de monitores e restaura o layout correspondente
# (ex.: notebook sozinho vs. notebook + monitor externo)
layouts auto

# Diagnóstico completo do ambiente
layouts doctor

# Mapa visual ASCII dos monitores e janelas do layout
layouts map "Trabalho"

# Restaurar automaticamente no login
layouts autostart "Trabalho"
layouts autostart auto --close-others   # modo auto: escolhe pelo setup de monitores
layouts autostart            # mostra se há autostart configurado
layouts autostart --remove   # desativa

# Exportar/importar layouts (para backup ou compartilhar setups)
layouts export "Trabalho" -o ~/trabalho.layout.json
layouts export --all -o ~/meus-layouts.json
layouts import ~/trabalho.layout.json
```

> 💡 Ao terminar um `restore`, o Layout Saver envia uma **notificação desktop** com o resumo. O autostart aguarda 8s após o login por padrão (`--delay` ajusta isso) para dar tempo do GNOME carregar a extensão.
>
> ⚠️ O recurso `--close-others` usa o método `CloseWindow` da extensão (v1.1.0+). Após atualizar o projeto, faça **logout/login** uma vez para o GNOME recarregar o código da extensão.

## 🎮 Interface TUI

Quando você executa `layouts` sem argumentos, abre uma interface interativa animada: título com gradiente que flui, linha divisória com "cometa" deslizante, seleção pulsante, relógio no cabeçalho, cores por monitor (256 cores quando o terminal suporta) e **animação de progresso** durante a restauração (spinner + etapa atual + barra `████░░`):

| Tecla | Ação |
|-------|------|
| `↑` / `↓` ou `j` / `k` | Navegar entre layouts salvos |
| `Enter` / `r` | Restaurar layout (reposiciona abertas e abre as que faltam) |
| `Shift+R` | Restaurar sempre abrindo novas instâncias |
| `X` (Shift+X) | Restaurar fechando janelas que não estão no layout |
| `c` | Criar novo grupo (opcionalmente já adicionando apps abertos) |
| `s` | Salvar layout atual |
| `a` | Selecionar apps abertos agora e adicionar ao grupo (`g` troca grupo, `c` add manual) |
| `v` | Ver janelas abertas agora (agrupadas por monitor) |
| `m` | Mapa visual ASCII dos monitores e janelas do layout |
| `e` | Editar grupo (`Enter` comando, `a` add abertos, `n` novo manual, `m` monitor, `x` remover) |
| `n` | Renomear layout selecionado |
| `d` | Excluir layout selecionado |
| `p` | Atualizar status/monitores/lista |
| `q` | Sair |

## 🔧 Solução de Problemas

### Comando `layouts` não encontrado

```bash
# Verifique se ~/.local/bin está no PATH
echo $PATH | grep -q "$HOME/.local/bin" || echo "Adicione ao PATH"

# Adicione ao ~/.bashrc
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

### Extensão não carrega no Wayland

Se `layouts status` mostrar que a extensão não está ativa:

1. Faça logout e login novamente
2. Execute `layouts status` novamente
3. Se ainda não funcionar, verifique os logs do GNOME Shell:
   ```bash
   journalctl /usr/bin/gnome-shell -f
   ```

### Erro "PyGObject (gi) não encontrado"

```bash
sudo apt install python3-gi gir1.2-glib-2.0
```

### Erro "gnome-shell não detectado"

Este utilitário foi feito especificamente para GNOME Shell 49/50. Verifique sua versão:

```bash
gnome-shell --version
```

### Layouts não restauram corretamente

- Verifique se os aplicativos estão instalados
- Alguns apps (Flatpak, Snap) podem precisar de comandos específicos
- Use `layouts current` para ver as janelas atuais e seus comandos

## 🧪 Desenvolvimento

### Executar testes

```bash
cd layout-saver
python3 -m unittest discover tests/ -v
```

### Estrutura do projeto

```
layout-saver/
├── extension/          # Extensão GNOME Shell (D-Bus bridge)
│   ├── extension.js    # Lógica da extensão
│   └── metadata.json   # Metadados (UUID, versão, shell-version)
├── layout_saver/       # Código Python
│   ├── apps.py         # Indexação de apps .desktop
│   ├── autostart.py    # Restauração automática no login
│   ├── bridge.py       # Comunicação D-Bus com extensão
│   ├── cli.py          # Interface de linha de comando
│   ├── doctor.py       # Diagnóstico do ambiente
│   ├── mapview.py      # Mapa ASCII dos monitores/janelas
│   ├── notify.py       # Notificações desktop (notify-send)
│   ├── restore.py      # Lógica de restauração de janelas
│   ├── store.py        # Armazenamento (JSON)
│   └── tui.py          # Interface interativa (TUI)
├── tests/              # Testes unitários
├── install.sh          # Script de instalação
├── layouts             # Wrapper do comando
├── image_layout.png    # Imagem de apresentação (README)
├── pyproject.toml      # Configuração do pacote Python
└── README.md           # Este arquivo
```

## 🗑️ Desinstalação

```bash
cd layout-saver
./install.sh --uninstall
```

Isso remove:
- O comando `layouts` de `~/.local/bin`
- A extensão `layout-bridge@local` de `~/.local/share/gnome-shell/extensions`
- Os arquivos copiados para `~/.local/share/layout-saver` (se usou `--copy`)

**Os layouts salvos são preservados** em `~/.config/layout-saver/layouts.json`.

## 📄 Licença

MIT License - veja o arquivo [LICENSE](LICENSE) para detalhes.

## 🤝 Contribuindo

Contribuições são bem-vindas! Sinta-se à vontade para:

1. Abrir uma issue para bugs ou sugestões
2. Fazer um fork do projeto
3. Criar uma branch para sua feature (`git checkout -b feature/nova-funcionalidade`)
4. Commit suas mudanças (`git commit -m 'Adiciona nova funcionalidade'`)
5. Push para a branch (`git push origin feature/nova-funcionalidade`)
6. Abrir um Pull Request
