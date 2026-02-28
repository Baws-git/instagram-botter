# SnapChatApp (MVP)

Prototype d'application sociale qui combine :
- **Messagerie style WhatsApp** (chat 1:1)
- **Messages éphémères style Snapchat** (durée en minutes)
- **Stories style Instagram** publiques et visibles sans numéro de téléphone
- **Abonnements** entre profils publics
- **Stories configurables jusqu'à 1 semaine (168h)**

## Lancer le projet

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r reqs.txt
python main.py
```

Ensuite ouvrir: <http://localhost:5000>

## Notes
- MVP éducatif (pas prêt pour la prod).
- Auth simple via cookie de session en mémoire (MVP).
- Stockage SQLite local dans `social.db`.
