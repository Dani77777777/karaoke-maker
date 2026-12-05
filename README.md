# Karaoke Maker

Transforma uma música num **vídeo de karaoke (MP4)**, sem intervenção: larga o ficheiro na página e ele separa a voz, ouve a letra, sincroniza palavra a palavra e gera o vídeo com o instrumental e a letra a encher ao ritmo do canto.

Tudo corre **no teu computador** (GPU NVIDIA se houver), sem serviços pagos nem envio de ficheiros para fora.

## Instalar (Windows 10 ou 11)

1. Descarrega o **`karaoke-maker-vX.Y.Z.zip`** da [última versão](https://github.com/Dani77777777/karaoke-maker/releases/latest).
2. Extrai o ZIP para uma pasta tua (por exemplo `Documentos\Karaoke Maker`).
3. Dois cliques em **`iniciar.bat`**. Na primeira vez instala tudo sozinho: Python 3.12, ffmpeg e as bibliotecas de IA. Demora 10 a 20 minutos e cria o atalho **Karaoke Maker** no ambiente de trabalho.
4. Abre-se o browser com a app. Arrasta uma música para lá.

> Se o Windows mostrar "O Windows protegeu o computador", carrega em **Mais informações → Executar mesmo assim**. Acontece com qualquer ficheiro descarregado que não seja assinado.

**Requisitos:** Windows 10 ou 11, cerca de 12 GB livres, 8 GB de RAM e internet na instalação e na primeira música (os modelos de IA, ~3 GB, descarregam-se uma vez).

- **Com placa NVIDIA** (recomendado): uma música de 4 minutos fica pronta em cerca de 5 a 7 minutos.
- **Sem placa NVIDIA:** também funciona, no processador, mas demora bastante mais (15 a 30 minutos por música).

## Atualizações automáticas

Sempre que abres a app, ela vê se há uma versão nova aqui no GitHub e instala-a sozinha antes de arrancar. As tuas músicas, vídeos e modelos ficam como estão. Sem internet, arranca na mesma com a versão que tens.

## Como usar

1. Abre o **Karaoke Maker** (atalho no ambiente de trabalho ou `iniciar.bat`).
2. Arrasta uma ou mais músicas para a página. Cada uma passa por **Áudio → Voz → Letra → Vídeo**.
3. No fim: **Descarregar MP4**. Se alguma palavra saiu mal, **Corrigir letra** e o vídeo é gerado de novo (só o vídeo, a parte pesada não se repete).

### Com o instrumental oficial

Se tens a música **e** o instrumental dela, escolhe **"Música + instrumental"** no topo da página e põe cada ficheiro no seu lugar (ou larga os dois de uma vez: se um tiver "instrumental", "karaoke", "sem voz"… no nome, ele percebe qual é qual).

- a **letra** sai da música com voz;
- o **som do vídeo** é o teu instrumental, intacto (melhor do que o reconstruído pelo Demucs);
- não precisam de começar ao mesmo tempo: o desfasamento é calculado sozinho (comparando o instrumental que o Demucs tira da música com o teu). Se os dois não parecerem da mesma versão, o cartão avisa.

### Linha de comandos

```powershell
.venv\Scripts\python -m karaoke "C:\caminho\musica.mp3" --lang pt
.venv\Scripts\python -m karaoke "C:\caminho\musica.mp3" --instrumental "C:\caminho\instrumental.mp3"
```

## Como funciona

| Etapa | Ferramenta | O que faz |
|---|---|---|
| Áudio | ffmpeg | lê qualquer formato (mp3, flac, m4a, ogg, vídeo…) |
| Voz | [Demucs](https://github.com/facebookresearch/demucs) `htdemucs` | separa a voz do instrumental |
| Letra | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) `large-v3-turbo` | transcreve a **voz isolada** (com 2.ª passagem nas partes com canto que ficaram sem letra) |
| Tempos | MMS da Meta (wav2vec2, via torchaudio) | **alinhamento forçado**: acerta o início de cada palavra na voz isolada; o fim acompanha a nota até a voz parar |
| Vídeo | ffmpeg + libass | fundo animado, onda do som, letra em legendas ASS com `\kf` (enchimento palavra a palavra) |

No vídeo: ecrã de título na introdução, duas filas de letra alternadas (a seguinte já à vista), contagem ● ● ● antes de a voz entrar e ♪ nas partes instrumentais.

## Estrutura

```
app.py              servidor web local (FastAPI); cada música corre num processo à parte
karaoke/
  pipeline.py       liga as etapas e retoma de onde parou se algo falhar
  separate.py       Demucs
  transcribe.py     faster-whisper (usa o cuDNN/cuBLAS que vêm com o PyTorch)
  align.py          alinha o instrumental oficial com a música com voz
  wordalign.py      acerta o tempo de cada palavra (alinhamento forçado MMS)
  lyrics.py         palavras -> linhas; aplica as correções mantendo os tempos
  subtitles.py      legendas de karaoke (.ass)
  render.py         vídeo MP4
  store.py          pastas de trabalho e estado
static/             a página (HTML/CSS/JS, sem build)
jobs/               uma pasta por música (áudio, voz, instrumental, letra, vídeo)
models/             modelos descarregados (apagar liberta o espaço)
```

## Notas

- **Porque não o VAD do faster-whisper:** o detetor de fala (Silero) corta notas longas e vocalizos; numa música real faltavam os últimos 20 s. Como a voz já vem isolada, usamos a energia dela para saber onde há canto.
- **Qualidade da letra:** muito boa em voz clara; nomes próprios, gíria ou vozes muito processadas podem sair trocados. Para isso existe o "Corrigir letra".
- **Língua:** "Automático" deteta sozinho; se errar, escolhe a língua antes de largar a música.
- **GPU:** com 4 GB de VRAM corre tudo na GPU. Sem GPU (ou se falhar) passa automaticamente para o processador (mais lento).
- **Codificação do vídeo:** usa NVENC (GPU) se o driver NVIDIA for ≥ 610; senão usa libx264 (CPU), ~0,7× a duração da música num portátil.
- Opções por variáveis de ambiente: `KARAOKE_WHISPER_MODEL` (ex.: `medium`), `KARAOKE_WHISPER_DEVICE=cpu`, `KARAOKE_PORT`.

## Publicar uma versão nova (para quem desenvolve)

1. Muda `__version__` em `karaoke/__init__.py` (por exemplo `1.1.0`) e faz commit.
2. `.venv\Scripts\python tools\release.py "O que mudou"`: cria a tag, o ZIP e a release no GitHub.

Na próxima vez que alguém abrir a app, ela atualiza-se. Uma pasta com `.git` (cópia de desenvolvimento) nunca se atualiza sozinha, para não apagar trabalho por publicar. A instalação usa versões fixas e testadas das bibliotecas (`requirements*.txt`); o PyTorch está fixo na 2.8 porque o alinhamento usa uma função que sai na 2.9.

## Licenças

- **Código:** [MIT](LICENSE).
- **Modelos descarregados na primeira utilização:** Demucs `htdemucs` (MIT), Whisper `large-v3-turbo` (MIT), alinhador MMS da Meta (CC BY-NC 4.0: **só para uso não comercial**).
- **ffmpeg:** instalado à parte pelo winget (licença GPL), não vem incluído.
- Usa só com músicas que podes usar (livres de direitos, tuas, ou com autorização).
