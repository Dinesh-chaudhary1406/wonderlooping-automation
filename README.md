# Data Race Video Pipeline

Ek command se automatic YouTube Shorts / Facebook Reels video:
**World Bank data → animated top-10 ranking → original music → MP4 + upload text.**

Sab free hai: Python, World Bank API, matplotlib, ffmpeg (bundled). Music code se generate hota hai, isliye copyright claim ka khatra nahi.

## Pehli baar setup

```powershell
python -m pip install pandas numpy matplotlib requests imageio-ffmpeg
```

## Roz ka use

```powershell
python make_video.py --list            # kaunse topics bane, kaunse baaki
python make_video.py --auto            # agla naya topic bana do
python make_video.py --auto --count 3  # agle 3 bana do
python make_video.py --topic gdp       # koi specific topic
```

Har video yahan banta hai: `output/<date>_<topic>/`
- `video.mp4` → YouTube Shorts + Facebook Reels + Instagram Reels pe upload karo
- `upload.txt` → title, description, tags (copy-paste karo)

## Upload se pehle 2-minute check (skip mat karna)
1. Video dekho: data sahi lag raha hai? (Koi country ajeeb jagah to nahi?)
2. `upload.txt` ka title/description paste karo.
3. YouTube Studio mein **schedule** karo (ek baar mein 7–14 videos).

## Naya topic kaise jode
`topics.json` mein ek block copy karke badlo. World Bank ke indicator codes yahan milte hain:
https://data.worldbank.org/indicator (kisi indicator pe click karo, URL mein code hota hai, jaise `SP.POP.TOTL`).

| Field | Matlab |
|---|---|
| `indicator` | World Bank code |
| `kind` | `usd`, `people`, `years`, `percent` |
| `min_population` | Chhote desh hatane ke liye (jaise per-capita topics mein) |
| `sec_per_year` | Har saal kitne second (default 1.4). Lambi date range ho to kam rakho. |
| `title_lines` | Video ke upar 2 lines |
| `highlights` | Title ke kaunse words rangeen dikhenge |
| `question` | End mein comment ke liye sawaal |

## Files
- `make_video.py`: main command
- `fetch_data.py`: World Bank se data (cache: `data_cache/`)
- `render.py`: video animation
- `music.py`: original background music
- `topics.json`: topic list
