# Système de Gestion Hôtelière — Réseau Local v1.0

Système complet de gestion hôtelière fonctionnant sur réseau local (LAN), sans connexion Internet requise.

---

## Fonctionnalités

- **Réception** (`/hotel`) — Tableau de bord complet : enregistrement, départ, gestion des services, paramètres
- **Restaurant** (`/restaurant`) — Terminal de vérification d'accès avec notifications en temps réel
- **Hammam** (`/steam`) — Terminal de vérification d'accès avec notifications en temps réel
- **Café** (`/cafe`) — Terminal de vérification d'accès avec notifications en temps réel
- **Notifications SSE** — Les terminaux reçoivent des alertes en temps réel à chaque enregistrement
- **Bilingue** — Français / Arabe (RTL) avec basculement instantané
- **Mode sombre / clair** — Thème sauvegardé par navigateur

---

## Installation rapide

### Prérequis

- Python 3.8 ou supérieur
- pip (gestionnaire de paquets Python)

### Étapes

1. **Ouvrir un terminal** (ou PowerShell sur Windows) dans le dossier `hotel_system`

2. **Créer un environnement virtuel** (recommandé) :
   ```bash
   python -m venv venv
   ```

3. **Activer l'environnement virtuel** :
   - Windows : `venv\Scripts\activate`
   - Linux/Mac : `source venv/bin/activate`

4. **Installer les dépendances** :
   ```bash
   pip install -r requirements.txt
   ```

5. **Lancer le serveur** :
   ```bash
   python app.py
   ```

6. **Accéder à l'application** : Ouvrir `http://localhost:5000` dans un navigateur

### Sur Windows — Démarrage rapide

Double-cliquer sur `start.bat` — il active le venv, installe les dépendances et lance le serveur automatiquement.

---

## Identifiants par défaut

| Paramètre       | Valeur        |
|------------------|---------------|
| Mot de passe     | `admin1234`   |
| Port serveur     | `5000`        |

### Changer le mot de passe

1. Se connecter à la réception (`/hotel`)
2. Cliquer sur **Paramètres** dans la barre de navigation
3. Onglet **Sécurité**
4. Entrer le mot de passe actuel, le nouveau, confirmer
5. Cliquer **Enregistrer**

---

## Changer le nom de l'hôtel et des services

1. Se connecter à la réception (`/hotel`)
2. Cliquer sur **Paramètres**
3. **Onglet Général** : modifier le nom de l'hôtel
4. **Onglet Services** : modifier les noms d'affichage (Restaurant, Hammam, Café)
5. Les changements sont reflétés sur tous les terminaux au prochain cycle de rafraîchissement (30 secondes max)

---

## Accès réseau local (LAN)

Tous les PCs doivent être connectés au **même réseau** (même switch/routeur).

### Trouver l'adresse IP du serveur

Sur le PC qui exécute le serveur :

**Windows :**
```cmd
ipconfig
```
Chercher l'adresse **IPv4** sous la carte réseau active (ex: `192.168.1.100`)

**Linux :**
```bash
ip addr show
```
ou
```bash
hostname -I
```

### Accéder depuis un autre PC

Ouvrir un navigateur et saisir :

| Terminal    | URL                                    |
|-------------|----------------------------------------|
| Réception   | `http://192.168.1.100:5000/`          |
| Restaurant  | `http://192.168.1.100:5000/restaurant`|
| Hammam      | `http://192.168.1.100:5000/steam`     |
| Café        | `http://192.168.1.100:5000/cafe`      |

*(Remplacer `192.168.1.100` par l'IP réelle du serveur)*

---

## Configurer une IP statique (Windows)

Pour éviter que l'IP du serveur change :

1. Ouvrir **Panneau de configuration** → **Réseau et Internet** → **Centre Réseau et partage**
2. Cliquer sur la connexion active → **Propriétés**
3. Sélectionner **Protocole Internet version 4 (TCP/IPv4)** → **Propriétés**
4. Cocher **Utiliser l'adresse IP suivante** :
   - Adresse IP : `192.168.1.100` (ou l'adresse souhaitée)
   - Masque de sous-réseau : `255.255.255.0`
   - Passerelle : `192.168.1.1` (votre routeur)
5. OK → Fermer

---

## Démarrage automatique — Service Windows avec NSSM

[NSSM](https://nssm.cc/) permet de transformer le serveur en service Windows qui démarre automatiquement au boot.

### Installation pas à pas

1. **Télécharger NSSM** depuis https://nssm.cc/download et extraire dans `C:\nssm`

2. **Ouvrir PowerShell en tant qu'Administrateur**

3. **Installer le service** :
   ```cmd
   C:\nssm\win64\nssm.exe install HotelSystem
   ```

4. **Dans la fenêtre qui s'ouvre, configurer** :
   - **Path** : `C:\chemin\vers\hotel_system\venv\Scripts\python.exe`
   - **Startup directory** : `C:\chemin\vers\hotel_system`
   - **Arguments** : `app.py`

5. Onglet **I/O** :
   - **Output (stdout)** : `C:\chemin\vers\hotel_system\logs\stdout.log`
   - **Error (stderr)** : `C:\chemin\vers\hotel_system\logs\stderr.log`
   - *(Créer le dossier `logs` au préalable)*

6. Cliquer **Install service**

7. **Démarrer le service** :
   ```cmd
   C:\nssm\win64\nssm.exe start HotelSystem
   ```

### Commandes utiles NSSM

```cmd
nssm start HotelSystem        # Démarrer
nssm stop HotelSystem         # Arrêter
nssm restart HotelSystem      # Redémarrer
nssm status HotelSystem       # Vérifier le statut
nssm remove HotelSystem       # Supprimer le service
```

---

## Notes importantes

- **Tous les PCs** doivent être sur le **même réseau/switch** pour communiquer
- Le serveur écoute sur le **port 5000** — s'assurer qu'il n'est pas bloqué par le pare-feu Windows
- Pour autoriser le port dans le pare-feu Windows :
  ```cmd
  netsh advfirewall firewall add rule name="Hotel System" dir=in action=allow protocol=TCP localport=5000
  ```
- La base de données SQLite (`hotel.db`) est créée automatiquement au premier lancement
- Les sessions restent valides entre les redémarrages du serveur (clé secrète persistée en base)
- Le mode WAL de SQLite est activé pour de meilleures performances en lecture concurrente

---

## Structure des fichiers

```
hotel_system/
├── app.py              ← Application Flask (routes, SSE, auth)
├── database.py         ← Initialisation DB, helpers, seeding
├── hotel.db            ← Base SQLite (auto-créée)
├── requirements.txt    ← Dépendances Python
├── start.bat           ← Script de démarrage Windows
├── README.md           ← Ce fichier
└── templates/
    ├── login.html      ← Page de connexion
    ├── hotel.html      ← Tableau de bord réception
    ├── restaurant.html ← Terminal restaurant
    ├── steam.html      ← Terminal hammam
    └── cafe.html       ← Terminal café
```

---

## Dépannage

| Problème | Solution |
|----------|----------|
| `ModuleNotFoundError: No module named 'flask'` | Exécuter `pip install -r requirements.txt` |
| Impossible d'accéder depuis un autre PC | Vérifier le pare-feu, l'IP, et que les PCs sont sur le même réseau |
| `Address already in use` | Un autre processus utilise le port 5000. Arrêter le processus ou changer le port dans `app.py` |
| Erreur bcrypt sur Windows | Installer les outils de build : `pip install --upgrade pip setuptools wheel` puis réessayer |
| Page blanche après connexion | Vider le cache du navigateur (Ctrl+Shift+Delete) |
