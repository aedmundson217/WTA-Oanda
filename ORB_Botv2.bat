@echo off
REM ORB_Botv2 — Asian-range breakout into the London open on OANDA, PRACTICE only, its own account (ORB_Botv2.cfg [OANDA] AccountId).
REM Settings: WTA-Bot-OANDA.cfg first, then ORB_Botv2.cfg on top.
REM Token: OANDA_ACCESS_TOKEN in the environment, or AccessToken in WTA-Bot-OANDA.cfg.
call C:\Projects\b-team\ibkr_mcp_server\venv\Scripts\activate.bat
cd /d C:\Projects\AI-Trading\WTA-Oanda
python C:\Projects\AI-Trading\WTA-Oanda\ORB_Botv2.py %*
