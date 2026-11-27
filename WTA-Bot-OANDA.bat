@echo off
REM WTA-Bot on OANDA (practice by default — see WTA-Bot-OANDA.cfg [OANDA])
REM Token: set OANDA_ACCESS_TOKEN (and optionally OANDA_ACCOUNT_ID) in the
REM environment, or fill AccessToken in the cfg.
call C:\Projects\b-team\ibkr_mcp_server\venv\Scripts\activate.bat
cd /d C:\Projects\AI-Trading\WTA-Oanda
python C:\Projects\AI-Trading\WTA-Oanda\WTA-Bot-OANDA.py %*
