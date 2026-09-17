import os
import sys

try:
    import yt_dlp
except ImportError:
    print("[!] yt-dlp is not installed. Install it via: pip install yt-dlp")
    sys.exit(1)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BGM_ROOT = os.path.join(BASE_DIR, "bgm_folder")

BGM_CATALOG = {
    "Meditation & Secluded Cultivation": [
        ("Moon in One's Cup", "Moon in One's Cup Yu-Peng Chen HOYO-MiX"),
        ("Bamboo Forest", "Bamboo Forest Tan Dun Crouching Tiger Hidden Dragon"),
        ("Secunda", "Secunda Jeremy Soule Skyrim"),
        ("Majula", "Majula Motoi Sakuraba Dark Souls II"),
        ("Reflections", "Reflections Toshio Masuda Naruto OST"),
    ],
    "Intense Duels & High-Stakes Combat": [
        ("Rex Incognito", "Rex Incognito Yu-Peng Chen Genshin Impact"),
        ("Silver for Monsters", "Silver for Monsters Marcin Przybylowicz Witcher 3"),
        ("Stand Up Be Strong", "Stand Up Be Strong Shiro Sagisu Bleach"),
        ("Master of Puppets Orchestral", "Master of Puppets Epic Orchestral Instrumental Samuel Kim"),
        ("Bury the Light Cut", "Bury the Light Instrumental Cut Casey Edwards"),
    ],
    "Ancient Tombs, Suspense & Scheming": [
        ("Ls Theme", "L's Theme Yoshihisa Hirano Death Note"),
        ("Ruins of the Past", "Ruins of the Past Yasunori Mitsuda Chrono Cross"),
        ("Firelink Shrine", "Firelink Shrine Motoi Sakuraba Dark Souls"),
        ("Mind Hunter", "Mind Hunter Mac Quayle Mr. Robot OST"),
        ("NecroDancer Subterranean Ambiance", "Crypt of the NecroDancer Ambient Chill Danny Baranowsky"),
    ],
    "Ascension, Hype & Climax": [
        ("Victory", "Victory Two Steps From Hell Instrumental"),
        ("Star Sky", "Star Sky Orchestral Instrumental Two Steps From Hell"),
        ("Decisive Battle", "Decisive Battle Shiro Sagisu Evangelion"),
        ("The Dawn", "The Dawn Dreamtale Era"),
        ("Dragonborn Ambient", "Dragonborn Acoustic Ambient Instrumental Jeremy Soule"),
    ],
    "Emotional Reflection & Tragic Farewell": [
        ("Sadness and Sorrow", "Sadness and Sorrow Toshio Masuda Naruto OST"),
        ("Weight of the World", "Weight of the World Instrumental Keiichi Okabe NieR Automata"),
        ("The Dragon Boy", "The Dragon Boy Joe Hisaishi Spirited Away"),
        ("Theme of Guts Ambient", "Theme of Guts Guitar Ambient Susumu Hirasawa"),
        ("Vow of Silence", "Vow of Silence Kevin Penkin Made in Abyss"),
    ],
    "Taverns, Cities & Carefree Wandering": [
        ("The Wolven Storm Tavern", "The Wolven Storm Lute Flute Solo Marcin Przybylowicz"),
        ("Mondstadt Day", "Mondstadt Day Yu-Peng Chen Genshin Impact"),
        ("Wind Scene", "Wind Scene 600 AD Orchestral Chrono Trigger Yasunori Mitsuda"),
        ("Rohan Valley Fiddle", "Rohan Valley Fiddle Howard Shore Lord of the Rings"),
        ("Village of the Blue Maiden", "Village of the Blue Maiden Koji Kondo Zelda"),
    ],
}

def download_all_bgms():
    os.makedirs(BGM_ROOT, exist_ok=True)
    print(f"[*] Root destination: {BGM_ROOT}\n")

    for category, tracks in BGM_CATALOG.items():
        category_dir = os.path.join(BGM_ROOT, category)
        os.makedirs(category_dir, exist_ok=True)
        print(f"=== Category: {category} ===")

        for filename, search_query in tracks:
            output_template = os.path.join(category_dir, f"{filename}.%(ext)s")
            final_mp3_path = os.path.join(category_dir, f"{filename}.mp3")

            if os.path.exists(final_mp3_path):
                print(f"  [✓] Skipped (already exists): {filename}.mp3")
                continue

            print(f"  [>] Searching & Downloading: '{search_query}'...")
            ydl_opts = {
                "format": "bestaudio/best",
                "default_search": "ytsearch1:",
                "outtmpl": output_template,
                "quiet": True,
                "no_warnings": True,
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }],
            }

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([search_query])
                print(f"  [+] Saved: {filename}.mp3")
            except Exception as e:
                print(f"  [!] Failed to download '{filename}': {e}")

        print()

    print("[*] All downloads processed successfully.")

if __name__ == "__main__":
    download_all_bgms()