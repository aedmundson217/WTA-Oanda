@echo off
REM SuperTrendv2 1H bot — practice, its own account (SuperTrendv2.cfg [OANDA] AccountId).
REM Signals: SuperTrend_Signal_Engine.py on OANDA H1 candles. No webhook.
REM Settings: WTA-Bot-OANDA.cfg first, then SuperTrendv2.cfg on top.
REM Token: OANDA_ACCESS_TOKEN in the environment, or AccessToken in WTA-Bot-OANDA.cfg.
call C:\Projects\b-team\ibkr_mcp_server\venv\Scripts\activate.bat
cd /d C:\Projects\AI-Trading\WTA-Oanda
python C:\Projects\AI-Trading\WTA-Oanda\SuperTrendv2.py %*
