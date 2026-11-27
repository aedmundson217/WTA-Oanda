@echo off
REM PATrendTracer — EMA pullback on OANDA, PRACTICE only, its own account (PATrendTracer.cfg [OANDA] AccountId).
REM Settings: WTA-Bot-OANDA.cfg first, then PATrendTracer.cfg on top.
REM Token: OANDA_ACCESS_TOKEN in the environment, or AccessToken in WTA-Bot-OANDA.cfg.
call C:\Projects\b-team\ibkr_mcp_server\venv\Scripts\activate.bat
cd /d C:\Projects\AI-Trading\WTA-Oanda
python C:\Projects\AI-Trading\WTA-Oanda\PATrendTracer.py %*
