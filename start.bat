@echo off
chcp 65001 >nul
echo ========================================
echo   Système de Gestion Hôtelière
echo   Démarrage du serveur...
echo ========================================
echo.

REM Activate virtual environment if it exists
if exist venv\Scripts\activate.bat (
    echo [INFO] Activation de l'environnement virtuel...
    call venv\Scripts\activate.bat
)

echo [INFO] Installation des dépendances...
pip install -r requirements.txt

echo.
echo [INFO] Démarrage du serveur sur 0.0.0.0:5000
echo [INFO] Accès local: http://localhost:5000
echo [INFO] Accès réseau: http://VOTRE_IP:5000
echo.

REM Try tray mode first, fallback to console
python tray.py 2>nul || python app.py
pause
