@echo off
REM ORB_Bot — London + NY opening-range breakout on OANDA, PRACTICE only, its own account (ORB_Bot.cfg [OANDA] AccountId).
REM Settings: WTA-Bot-OANDA.cfg first, then ORB_Bot.cfg on top.
REM Token: OANDA_ACCESS_TOKEN in the environment, or AccessToken in WTA-Bot-OANDA.cfg.
call C:\Projects\b-team\ibkr_mcp_server\venv\Scripts\activate.bat
cd /d C:\Projects\AI-Trading\WTA-Oanda
python C:\Projects\AI-Trading\WTA-Oanda\ORB_Bot.py %*
