# Assistant IA pour streamer

![Schéma des interactions vocales et du chat](assets/topic.png)

L’assistant attend un mot-clé sur le microphone. Il enregistre ensuite cinq
secondes, fait transcrire la question par Whisper et lit la réponse avec
ElevenLabs. Il conserve en mémoire les cinq derniers échanges vocaux.
Les commandes Twitch utilisent un contexte distinct.

## Installation

1. Créer un environnement virtuel Python. Installer PortAudio et FFmpeg.
   Sous Debian, les paquets utiles sont `portaudio19-dev`, `libasound2-dev`
   et `ffmpeg`.
2. Exécuter `python -m pip install -r requirements.txt`.
3. Copier `.env.example` dans `.env`. Garder les clés hors du dépôt.
4. Fournir `OPENAI_API_KEY`, `ELEVENLAB_API_KEY` et `ELEVENLAB_VOICE_ID`.
   `OPENAI_ORG` est facultatif. Définir `OPENAI_MODEL` si le modèle historique
   n’est plus accessible avec le compte.
5. Dans la [console Picovoice](https://console.picovoice.ai/), créer un mot-clé
   compatible avec la plateforme utilisée. Renseigner `ACCES_KEY_PORCUPINE`,
   `KEYWORD_PATH_PORCUPINE` et `MODEL_PATH_PROCUPINE`. Ces noms conservent
   l’orthographe historique pour accepter les configurations existantes.
6. Ajouter éventuellement des introductions MP3 dans `voix_intro/`.
7. Exécuter `python main.py`. Utiliser Ctrl+C pour arrêter.

## Chat Twitch facultatif

Définir `TOKEN_TWITCH` avec un jeton de lecture du chat et
`USERNAME_TWITCH` avec le nom de la chaîne. Définir `TWITCH_NICKNAME`
si le compte du jeton diffère de la chaîne. La connexion IRC utilise TLS.
En cas de déconnexion, le microphone reste actif. Relancer le programme pour
rétablir le chat.

La commande `!yomanu ta question` déclenche une réponse orale. Au plus une
commande est traitée toutes les dix secondes. Les enregistrements temporaires
sont supprimés après transcription. Le traitement transmet du contenu à
des fournisseurs externes et peut engendrer des frais. Prévenir les participants
avant de lancer l’assistant.

## Vérification hors ligne

`python -m unittest test_assistant` simule le microphone, Twitch et les réponses
du modèle. Cette commande fonctionne sans clés ni matériel audio.
