Install python dependencies: 
pip install playwright

Install Playwright's browser libraries:
playwright install chromium 

For running the script:
python scrapper.py

A visible browser window will open automatically. You will see it does :

Navigate to the QuickSight dashboard
Log in with the provided credentials
Scroll through the data table
Close once all rows are captured and saved to output.json
The results are saved to output.json in the same directory.

