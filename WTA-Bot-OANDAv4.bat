@echo off
REM WTA-Bot OANDA v2 — practice, its own account (WTA-Bot-OANDAv4.cfg [OANDA] AccountId).
REM Settings: WTA-Bot-OANDA.cfg first, then WTA-Bot-OANDAv4.cfg on top.
REM Token: OANDA_ACCESS_TOKEN in the environment, or AccessToken in WTA-Bot-OANDA.cfg.
call C:\Projects\b-team\ibkr_mcp_server\venv\Scripts\activate.bat
cd /d C:\Projects\AI-Trading\WTA-Oanda
python C:\Projects\AI-Trading\WTA-Oanda\WTA-Bot-OANDAv4.py %*
