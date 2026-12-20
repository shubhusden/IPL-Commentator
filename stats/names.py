"""Roster-aware deterministic player name and alias resolution."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Literal

# Well-known spoken full names / nicknames -> verified Cricsheet identifier.
# Only used when Cricsheet stores initials or omits a spoken nickname/first name.
SPOKEN_ALIASES: dict[str, str] = {
    "rinku": "RK Singh",
    "rinku singh": "RK Singh",
    "dayal": "Yash Dayal",
    "yash dayal": "Yash Dayal",
    "dhoni": "MS Dhoni",
    "ms dhoni": "MS Dhoni",
    "msd": "MS Dhoni",
    "mahi": "MS Dhoni",
    "mahendra singh dhoni": "MS Dhoni",
    "kohli": "V Kohli",
    "virat": "V Kohli",
    "virat kohli": "V Kohli",
    "rohit": "RG Sharma",
    "rohit sharma": "RG Sharma",
    "hitman": "RG Sharma",
    "bumrah": "JJ Bumrah",
    "jasprit": "JJ Bumrah",
    "jasprit bumrah": "JJ Bumrah",
    "boom": "JJ Bumrah",
    "hardik": "HH Pandya",
    "hardik pandya": "HH Pandya",
    "krunal": "KH Pandya",
    "krunal pandya": "KH Pandya",
    "suryakumar": "SA Yadav",
    "suryakumar yadav": "SA Yadav",
    "surya": "SA Yadav",
    "sky": "SA Yadav",
    "umesh": "UT Yadav",
    "umesh yadav": "UT Yadav",
    "jadeja": "RA Jadeja",
    "jaddu": "RA Jadeja",
    "ravindra jadeja": "RA Jadeja",
    "gill": "Shubman Gill",
    "shubman": "Shubman Gill",
    "shubhman": "Shubman Gill",
    "shubman gill": "Shubman Gill",
    "shubhman gill": "Shubman Gill",
    "tewatia": "R Tewatia",
    "rahul tewatia": "R Tewatia",
    "rashid": "Rashid Khan",
    "rashid khan": "Rashid Khan",
    "shami": "Mohammed Shami",
    "mohammed shami": "Mohammed Shami",
    "mohammad shami": "Mohammed Shami",
    "siraj": "Mohammed Siraj",
    "mohammed siraj": "Mohammed Siraj",
    "mohammad siraj": "Mohammed Siraj",
    "narine": "SP Narine",
    "sunil narine": "SP Narine",
    "sunil": "SP Narine",
    "russell": "AD Russell",
    "andre russell": "AD Russell",
    "dre russ": "AD Russell",
    "nitish rana": "N Rana",
    "rana": "N Rana",
    "harshit rana": "Harshit Rana",
    "varun": "CV Varun",
    "varun chakravarthy": "CV Varun",
    "varun chakraborty": "CV Varun",
    "chakravarthy": "CV Varun",
    "cv varun": "CV Varun",
    "suyash": "Suyash Sharma",
    "suyash sharma": "Suyash Sharma",
    "chahal": "YS Chahal",
    "yuzi": "YS Chahal",
    "yuzvendra chahal": "YS Chahal",
    "ashwin": "R Ashwin",
    "ravichandran ashwin": "R Ashwin",
    "bhuvneshwar": "B Kumar",
    "bhuvneshwar kumar": "B Kumar",
    "bhuvi": "B Kumar",
    "axar": "AR Patel",
    "axar patel": "AR Patel",
    "kl rahul": "KL Rahul",
    "pant": "RR Pant",
    "rishabh": "RR Pant",
    "rishabh pant": "RR Pant",
    "samson": "SV Samson",
    "sanju": "SV Samson",
    "sanju samson": "SV Samson",
    "shreyas": "SS Iyer",
    "shreyas iyer": "SS Iyer",
    "venkatesh": "VR Iyer",
    "venkatesh iyer": "VR Iyer",
    "venky": "VR Iyer",
    "venky iyer": "VR Iyer",
    "harshal": "HV Patel",
    "harshal patel": "HV Patel",
    "jagadeesan": "N Jagadeesan",
    "narayan jagadeesan": "N Jagadeesan",
    "n jagadeesan": "N Jagadeesan",
    "gurbaz": "Rahmanullah Gurbaz",
    "rahmanullah gurbaz": "Rahmanullah Gurbaz",
    "sai sudharsan": "B Sai Sudharsan",
    "sudharsan": "B Sai Sudharsan",
    "vijay shankar": "V Shankar",
    "shankar": "V Shankar",
    "abhinav manohar": "A Manohar",
    "manohar": "A Manohar",
    "wriddhiman saha": "WP Saha",
    "saha": "WP Saha",
    "shardul": "SN Thakur",
    "shardul thakur": "SN Thakur",
    "lockie": "LH Ferguson",
    "lockie ferguson": "LH Ferguson",
    "alzarri": "AS Joseph",
    "alzarri joseph": "AS Joseph",
    "josh little": "J Little",
    "david miller": "DA Miller",
    "miller": "DA Miller",
    "ab de villiers": "AB de Villiers",
    "de villiers": "AB de Villiers",
    "abd": "AB de Villiers",
    "faf": "F du Plessis",
    "faf du plessis": "F du Plessis",
    "du plessis": "F du Plessis",
    "ruturaj": "RD Gaikwad",
    "ruturaj gaikwad": "RD Gaikwad",
    "gaikwad": "RD Gaikwad",
    "ishan": "Ishan Kishan",
    "ishan kishan": "Ishan Kishan",
    "kishan": "Ishan Kishan",
    "yashasvi": "YBK Jaiswal",
    "yashasvi jaiswal": "YBK Jaiswal",
    "jaiswal": "YBK Jaiswal",
    "heinrich klaasen": "H Klaasen",
    "klaasen": "H Klaasen",
    "travis head": "TM Head",
    "abhishek sharma": "Abhishek Sharma",
    "rajat patidar": "RM Patidar",
    "patidar": "RM Patidar",
    "shivam dube": "S Dube",
    "dube": "S Dube",
    "tilak varma": "Tilak Varma",
    "tilak": "Tilak Varma",
    "nehal wadhera": "N Wadhera",
    "nitish kumar reddy": "Nithish Kumar Reddy",
    "nithish kumar reddy": "Nithish Kumar Reddy",
    "jos buttler": "JC Buttler",
    "buttler": "JC Buttler",
    "ben stokes": "BA Stokes",
    "stokes": "BA Stokes",
    "glenn maxwell": "GJ Maxwell",
    "maxwell": "GJ Maxwell",
    "chris gayle": "CH Gayle",
    "gayle": "CH Gayle",
    "suresh raina": "SK Raina",
    "raina": "SK Raina",
    "lasith malinga": "SL Malinga",
    "malinga": "SL Malinga",
    "kieron pollard": "KA Pollard",
    "pollard": "KA Pollard",
    "dwayne bravo": "DJ Bravo",
    "dj bravo": "DJ Bravo",
    "sam curran": "SM Curran",
    "deepak chahar": "DL Chahar",
    "rahul chahar": "RD Chahar",
    "kuldeep": "Kuldeep Yadav",
    "kuldeep yadav": "Kuldeep Yadav",
    "ravi bishnoi": "Ravi Bishnoi",
    "bishnoi": "Ravi Bishnoi",
    "arshdeep": "Arshdeep Singh",
    "arshdeep singh": "Arshdeep Singh",
    "mitchell starc": "MA Starc",
    "starc": "MA Starc",
    "pat cummins": "PJ Cummins",
    "cummins": "PJ Cummins",
    "josh hazlewood": "JR Hazlewood",
    "hazlewood": "JR Hazlewood",
    "trent boult": "TA Boult",
    "boult": "TA Boult",
    "kagiso rabada": "K Rabada",
    "rabada": "K Rabada",
    "anrich nortje": "A Nortje",
    "nortje": "A Nortje",
    "liam livingstone": "LS Livingstone",
    "livingstone": "LS Livingstone",
    "phil salt": "PD Salt",
    "quinton de kock": "Q de Kock",
    "de kock": "Q de Kock",
    "marcus stoinis": "MP Stoinis",
    "stoinis": "MP Stoinis",
    "mitchell marsh": "MR Marsh",
    "cameron green": "C Green",
    "tim david": "TH David",
    "riyan parag": "R Parag",
    "parag": "R Parag",
    "david warner": "DA Warner",
    "warner": "DA Warner",
    "nicholas pooran": "N Pooran",
    "pooran": "N Pooran",
    "shikhar dhawan": "S Dhawan",
    "dhawan": "S Dhawan",
    "ajinkya rahane": "AM Rahane",
    "rahane": "AM Rahane",
    "gautam gambhir": "G Gambhir",
    "gambhir": "G Gambhir",
    "virender sehwag": "V Sehwag",
    "sehwag": "V Sehwag",
    "sachin": "SR Tendulkar",
    "sachin tendulkar": "SR Tendulkar",
    "tendulkar": "SR Tendulkar",
    "sourav ganguly": "SC Ganguly",
    "ganguly": "SC Ganguly",
    "rahul dravid": "R Dravid",
    "dravid": "R Dravid",
    "yuvraj": "Yuvraj Singh",
    "yuvraj singh": "Yuvraj Singh",
    "dinesh karthik": "KD Karthik",
    # Check "M Ashwin" / "R Ashwin" etc. — keep multi-token exact surname disambiguation honest.
    "dk": "KD Karthik",
    "karthik": "KD Karthik",
    "kane williamson": "KS Williamson",
    "williamson": "KS Williamson",
    "steve smith": "SPD Smith",
    "steven smith": "SPD Smith",
    "aaron finch": "AJ Finch",
    "morne morkel": "M Morkel",
    "dale steyn": "DW Steyn",
    "steyn": "DW Steyn",
    "zaheer khan": "Z Khan",
    "zaheer": "Z Khan",
    "amit mishra": "A Mishra",
    "harbhajan": "Harbhajan Singh",
    "harbhajan singh": "Harbhajan Singh",
    "piyush chawla": "PP Chawla",
    "chawla": "PP Chawla",
    "sandeep sharma": "Sandeep Sharma",
    "avesh": "Avesh Khan",
    "avesh khan": "Avesh Khan",
    "natarajan": "T Natarajan",
    "t natarajan": "T Natarajan",
    "mukesh kumar": "Mukesh Kumar",
    "khaleel ahmed": "KK Ahmed",
    "mohit sharma": "MM Sharma",
    "ishant sharma": "I Sharma",
    "ishant": "I Sharma",
    "prasidh krishna": "M Prasidh Krishna",
    "prasidh": "M Prasidh Krishna",
    "devdutt padikkal": "D Padikkal",
    "padikkal": "D Padikkal",
    "mayank agarwal": "MA Agarwal",
    "rahul tripathi": "RA Tripathi",
    "tripathi": "RA Tripathi",
    "manish pandey": "MK Pandey",
    "deepak hooda": "DJ Hooda",
    "shimron hetmyer": "SO Hetmyer",
    "hetmyer": "SO Hetmyer",
    "rovman powell": "R Powell",
    "devon conway": "DP Conway",
    "conway": "DP Conway",
    "rachin ravindra": "R Ravindra",
    "daryl mitchell": "DJ Mitchell",
    "mitchell santner": "MJ Santner",
    "santner": "MJ Santner",
    "moeen ali": "MM Ali",
    "tristan stubbs": "T Stubbs",
    "stubbs": "T Stubbs",
    "jake fraser mcgurk": "J Fraser-McGurk",
    "shashank singh": "Shashank Singh",
    "ashutosh sharma": "Ashutosh Sharma",
    "jitesh sharma": "JM Sharma",
    "jitesh": "JM Sharma",
    "harpreet brar": "Harpreet Brar",
    "matheesha pathirana": "M Pathirana",
    "pathirana": "M Pathirana",
    "noor ahmad": "Noor Ahmad",
    "marco jansen": "M Jansen",
    "jansen": "M Jansen",
}

CANONICAL_TEAM: dict[str, str] = {
    "Royal Challengers Bangalore": "Royal Challengers Bengaluru",
    "Royal Challengers Bengaluru": "Royal Challengers Bengaluru",
    "Delhi Daredevils": "Delhi Capitals",
    "Delhi Capitals": "Delhi Capitals",
    "Kings XI Punjab": "Punjab Kings",
    "Punjab Kings": "Punjab Kings",
    "Rising Pune Supergiants": "Rising Pune Supergiant",
    "Rising Pune Supergiant": "Rising Pune Supergiant",
}

TEAM_ALIASES: dict[str, str] = {
    "csk": "Chennai Super Kings",
    "chennai": "Chennai Super Kings",
    "chennai super kings": "Chennai Super Kings",
    "super kings": "Chennai Super Kings",
    "mi": "Mumbai Indians",
    "mumbai": "Mumbai Indians",
    "mumbai indians": "Mumbai Indians",
    "indians": "Mumbai Indians",
    "kkr": "Kolkata Knight Riders",
    "kolkata": "Kolkata Knight Riders",
    "kolkata knight riders": "Kolkata Knight Riders",
    "knight riders": "Kolkata Knight Riders",
    "rcb": "Royal Challengers Bengaluru",
    "bangalore": "Royal Challengers Bengaluru",
    "bengaluru": "Royal Challengers Bengaluru",
    "royal challengers": "Royal Challengers Bengaluru",
    "royal challengers bangalore": "Royal Challengers Bengaluru",
    "royal challengers bengaluru": "Royal Challengers Bengaluru",
    "gt": "Gujarat Titans",
    "gujarat": "Gujarat Titans",
    "gujarat titans": "Gujarat Titans",
    "titans": "Gujarat Titans",
    "gl": "Gujarat Lions",
    "gujarat lions": "Gujarat Lions",
    "srh": "Sunrisers Hyderabad",
    "hyderabad": "Sunrisers Hyderabad",
    "sunrisers": "Sunrisers Hyderabad",
    "sunrisers hyderabad": "Sunrisers Hyderabad",
    "dec": "Deccan Chargers",
    "deccan": "Deccan Chargers",
    "deccan chargers": "Deccan Chargers",
    "rr": "Rajasthan Royals",
    "rajasthan": "Rajasthan Royals",
    "rajasthan royals": "Rajasthan Royals",
    "royals": "Rajasthan Royals",
    "dc": "Delhi Capitals",
    "dd": "Delhi Capitals",
    "delhi": "Delhi Capitals",
    "delhi capitals": "Delhi Capitals",
    "delhi daredevils": "Delhi Capitals",
    "capitals": "Delhi Capitals",
    "daredevils": "Delhi Capitals",
    "pbks": "Punjab Kings",
    "kxip": "Punjab Kings",
    "punjab": "Punjab Kings",
    "punjab kings": "Punjab Kings",
    "kings xi": "Punjab Kings",
    "kings xi punjab": "Punjab Kings",
    "lsg": "Lucknow Super Giants",
    "lucknow": "Lucknow Super Giants",
    "lucknow super giants": "Lucknow Super Giants",
    "super giants": "Lucknow Super Giants",
    "rps": "Rising Pune Supergiant",
    "rising pune supergiant": "Rising Pune Supergiant",
    "rising pune supergiants": "Rising Pune Supergiant",
    "pune supergiant": "Rising Pune Supergiant",
    "pwi": "Pune Warriors",
    "pune warriors": "Pune Warriors",
    "ktk": "Kochi Tuskers Kerala",
    "kochi": "Kochi Tuskers Kerala",
    "kochi tuskers": "Kochi Tuskers Kerala",
    "kochi tuskers kerala": "Kochi Tuskers Kerala",
}

# Spoken venue / city aliases -> ("venue" | "city", canonical value).
VENUE_ALIASES: dict[str, tuple[str, str]] = {
    "eden gardens kolkata": ("venue", "Eden Gardens, Kolkata"),
    "eden gardens": ("venue", "Eden Gardens, Kolkata"),
    "eden": ("venue", "Eden Gardens, Kolkata"),
    "wankhede stadium mumbai": ("venue", "Wankhede Stadium, Mumbai"),
    "wankhede stadium": ("venue", "Wankhede Stadium, Mumbai"),
    "wankhede": ("venue", "Wankhede Stadium, Mumbai"),
    "brabourne stadium mumbai": ("venue", "Brabourne Stadium, Mumbai"),
    "brabourne stadium": ("venue", "Brabourne Stadium, Mumbai"),
    "brabourne": ("venue", "Brabourne Stadium, Mumbai"),
    "dr dy patil sports academy navi mumbai": ("venue", "Dr DY Patil Sports Academy, Navi Mumbai"),
    "dr dy patil sports academy": ("venue", "Dr DY Patil Sports Academy, Navi Mumbai"),
    "dy patil stadium": ("venue", "Dr DY Patil Sports Academy, Navi Mumbai"),
    "dy patil": ("venue", "Dr DY Patil Sports Academy, Navi Mumbai"),
    "m chinnaswamy stadium bengaluru": ("venue", "M Chinnaswamy Stadium, Bengaluru"),
    "m chinnaswamy stadium bangalore": ("venue", "M Chinnaswamy Stadium, Bengaluru"),
    "m chinnaswamy stadium": ("venue", "M Chinnaswamy Stadium, Bengaluru"),
    "chinnaswamy stadium": ("venue", "M Chinnaswamy Stadium, Bengaluru"),
    "chinnaswamy": ("venue", "M Chinnaswamy Stadium, Bengaluru"),
    "ma chidambaram stadium chepauk chennai": ("venue", "MA Chidambaram Stadium, Chepauk, Chennai"),
    "ma chidambaram stadium chepauk": ("venue", "MA Chidambaram Stadium, Chepauk, Chennai"),
    "ma chidambaram stadium": ("venue", "MA Chidambaram Stadium, Chepauk, Chennai"),
    "chidambaram stadium": ("venue", "MA Chidambaram Stadium, Chepauk, Chennai"),
    "chepauk": ("venue", "MA Chidambaram Stadium, Chepauk, Chennai"),
    "arun jaitley stadium delhi": ("venue", "Arun Jaitley Stadium, Delhi"),
    "arun jaitley stadium": ("venue", "Arun Jaitley Stadium, Delhi"),
    "arun jaitley": ("venue", "Arun Jaitley Stadium, Delhi"),
    "feroz shah kotla delhi": ("venue", "Arun Jaitley Stadium, Delhi"),
    "feroz shah kotla": ("venue", "Arun Jaitley Stadium, Delhi"),
    "kotla": ("venue", "Arun Jaitley Stadium, Delhi"),
    "narendra modi stadium ahmedabad": ("venue", "Narendra Modi Stadium, Ahmedabad"),
    "narendra modi stadium": ("venue", "Narendra Modi Stadium, Ahmedabad"),
    "narendra modi": ("venue", "Narendra Modi Stadium, Ahmedabad"),
    "sardar patel stadium motera": ("venue", "Narendra Modi Stadium, Ahmedabad"),
    "motera": ("venue", "Narendra Modi Stadium, Ahmedabad"),
    "rajiv gandhi international stadium uppal hyderabad": ("venue", "Rajiv Gandhi International Stadium, Uppal, Hyderabad"),
    "rajiv gandhi international stadium uppal": ("venue", "Rajiv Gandhi International Stadium, Uppal, Hyderabad"),
    "rajiv gandhi international stadium": ("venue", "Rajiv Gandhi International Stadium, Uppal, Hyderabad"),
    "uppal": ("venue", "Rajiv Gandhi International Stadium, Uppal, Hyderabad"),
    "punjab cricket association is bindra stadium mohali": ("venue", "Punjab Cricket Association IS Bindra Stadium, Mohali"),
    "is bindra stadium": ("venue", "Punjab Cricket Association IS Bindra Stadium, Mohali"),
    "mohali stadium": ("venue", "Punjab Cricket Association IS Bindra Stadium, Mohali"),
    "mohali": ("venue", "Punjab Cricket Association IS Bindra Stadium, Mohali"),
    "maharaja yadavindra singh international cricket stadium new chandigarh": ("venue", "Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh"),
    "mullanpur stadium": ("venue", "Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh"),
    "mullanpur": ("venue", "Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh"),
    "new chandigarh": ("venue", "Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh"),
    "maharashtra cricket association stadium pune": ("venue", "Maharashtra Cricket Association Stadium, Pune"),
    "maharashtra cricket association stadium": ("venue", "Maharashtra Cricket Association Stadium, Pune"),
    "subrata roy sahara stadium": ("venue", "Maharashtra Cricket Association Stadium, Pune"),
    "mca stadium": ("venue", "Maharashtra Cricket Association Stadium, Pune"),
    "mca pune": ("venue", "Maharashtra Cricket Association Stadium, Pune"),
    "sawai mansingh stadium jaipur": ("venue", "Sawai Mansingh Stadium, Jaipur"),
    "sawai mansingh stadium": ("venue", "Sawai Mansingh Stadium, Jaipur"),
    "sawai mansingh": ("venue", "Sawai Mansingh Stadium, Jaipur"),
    "ekana cricket stadium lucknow": ("venue", "Ekana Cricket Stadium, Lucknow"),
    "ekana cricket stadium": ("venue", "Ekana Cricket Stadium, Lucknow"),
    "ekana stadium": ("venue", "Ekana Cricket Stadium, Lucknow"),
    "ekana": ("venue", "Ekana Cricket Stadium, Lucknow"),
    "barsapara cricket stadium guwahati": ("venue", "Barsapara Cricket Stadium, Guwahati"),
    "barsapara stadium": ("venue", "Barsapara Cricket Stadium, Guwahati"),
    "barsapara": ("venue", "Barsapara Cricket Stadium, Guwahati"),
    "himachal pradesh cricket association stadium dharamsala": ("venue", "Himachal Pradesh Cricket Association Stadium, Dharamsala"),
    "hpca stadium": ("venue", "Himachal Pradesh Cricket Association Stadium, Dharamsala"),
    "dharamsala": ("city", "Dharamsala"),
    "dharamshala": ("city", "Dharamsala"),
    "holkar cricket stadium indore": ("venue", "Holkar Cricket Stadium, Indore"),
    "holkar stadium": ("venue", "Holkar Cricket Stadium, Indore"),
    "holkar": ("venue", "Holkar Cricket Stadium, Indore"),
    "barabati stadium cuttack": ("venue", "Barabati Stadium, Cuttack"),
    "barabati": ("venue", "Barabati Stadium, Cuttack"),
    "green park kanpur": ("venue", "Green Park, Kanpur"),
    "green park": ("venue", "Green Park, Kanpur"),
    "jsca international stadium complex ranchi": ("venue", "JSCA International Stadium Complex, Ranchi"),
    "jsca stadium": ("venue", "JSCA International Stadium Complex, Ranchi"),
    "shaheed veer narayan singh international stadium raipur": ("venue", "Shaheed Veer Narayan Singh International Stadium, Raipur"),
    "saurashtra cricket association stadium rajkot": ("venue", "Saurashtra Cricket Association Stadium, Rajkot"),
    "aca vdca cricket stadium visakhapatnam": ("venue", "ACA-VDCA Cricket Stadium, Visakhapatnam"),
    "aca vdca": ("venue", "ACA-VDCA Cricket Stadium, Visakhapatnam"),
    "vdca": ("venue", "ACA-VDCA Cricket Stadium, Visakhapatnam"),
    "nehru stadium kochi": ("venue", "Nehru Stadium, Kochi"),
    "vidarbha cricket association stadium jamtha nagpur": ("venue", "Vidarbha Cricket Association Stadium, Jamtha, Nagpur"),
    "dubai international cricket stadium": ("venue", "Dubai International Cricket Stadium"),
    "sharjah cricket stadium": ("venue", "Sharjah Cricket Stadium"),
    "sheikh zayed stadium abu dhabi": ("venue", "Sheikh Zayed Stadium, Abu Dhabi"),
    "sheikh zayed stadium": ("venue", "Sheikh Zayed Stadium, Abu Dhabi"),
    "zayed cricket stadium": ("venue", "Sheikh Zayed Stadium, Abu Dhabi"),
    "kingsmead durban": ("venue", "Kingsmead, Durban"),
    "kingsmead": ("venue", "Kingsmead, Durban"),
    "newlands cape town": ("venue", "Newlands, Cape Town"),
    "newlands": ("venue", "Newlands, Cape Town"),
    "supersport park centurion": ("venue", "SuperSport Park, Centurion"),
    "supersport park": ("venue", "SuperSport Park, Centurion"),
    "wanderers stadium johannesburg": ("venue", "Wanderers Stadium, Johannesburg"),
    "wanderers": ("venue", "Wanderers Stadium, Johannesburg"),
    "kolkata": ("city", "Kolkata"),
    "mumbai": ("city", "Mumbai"),
    "navi mumbai": ("city", "Navi Mumbai"),
    "bengaluru": ("city", "Bengaluru"),
    "bangalore": ("city", "Bengaluru"),
    "chennai": ("city", "Chennai"),
    "delhi": ("city", "Delhi"),
    "ahmedabad": ("city", "Ahmedabad"),
    "hyderabad": ("city", "Hyderabad"),
    "chandigarh": ("city", "Mohali"),
    "jaipur": ("city", "Jaipur"),
    "lucknow": ("city", "Lucknow"),
    "pune": ("city", "Pune"),
    "guwahati": ("city", "Guwahati"),
    "indore": ("city", "Indore"),
    "visakhapatnam": ("city", "Visakhapatnam"),
    "vizag": ("city", "Visakhapatnam"),
    "rajkot": ("city", "Rajkot"),
    "ranchi": ("city", "Ranchi"),
    "raipur": ("city", "Raipur"),
    "kanpur": ("city", "Kanpur"),
    "cuttack": ("city", "Cuttack"),
    "kochi": ("city", "Kochi"),
    "nagpur": ("city", "Nagpur"),
    "dubai": ("city", "Dubai"),
    "sharjah": ("city", "Sharjah"),
    "abu dhabi": ("city", "Abu Dhabi"),
    "durban": ("city", "Durban"),
    "cape town": ("city", "Cape Town"),
    "centurion": ("city", "Centurion"),
    "johannesburg": ("city", "Johannesburg"),
    "port elizabeth": ("city", "Port Elizabeth"),
    "bloemfontein": ("city", "Bloemfontein"),
    "east london": ("city", "East London"),
    "kimberley": ("city", "Kimberley"),
}

TEAM_SHORT_NAMES: dict[str, str] = {
    "Chennai Super Kings": "Chennai",
    "Deccan Chargers": "Deccan",
    "Delhi Capitals": "Delhi",
    "Delhi Daredevils": "Delhi",
    "Gujarat Lions": "Gujarat Lions",
    "Gujarat Titans": "Gujarat",
    "Kings XI Punjab": "Punjab",
    "Kochi Tuskers Kerala": "Kochi",
    "Kolkata Knight Riders": "Kolkata",
    "Lucknow Super Giants": "Lucknow",
    "Mumbai Indians": "Mumbai",
    "Pune Warriors": "Pune Warriors",
    "Punjab Kings": "Punjab",
    "Rajasthan Royals": "Rajasthan",
    "Rising Pune Supergiant": "Pune",
    "Rising Pune Supergiants": "Pune",
    "Royal Challengers Bangalore": "Bengaluru",
    "Royal Challengers Bengaluru": "Bengaluru",
    "Sunrisers Hyderabad": "Hyderabad",
}

PLAYER_SPOKEN_NAMES: dict[str, str] = {
    "RK Singh": "Rinku",
    "MS Dhoni": "Dhoni",
    "Yash Dayal": "Dayal",
    "V Kohli": "Kohli",
    "RG Sharma": "Rohit",
    "JJ Bumrah": "Bumrah",
    "UT Yadav": "Umesh Yadav",
    "R Tewatia": "Tewatia",
    "Rashid Khan": "Rashid Khan",
    "AB de Villiers": "de Villiers",
    "CV Varun": "Varun Chakravarthy",
}

PLAYER_DISPLAY_NAMES: dict[str, str] = {
    "RK Singh": "Rinku Singh",
    "UT Yadav": "Umesh Yadav",
    "M Jansen": "Marco Jansen",
    "R Tewatia": "Rahul Tewatia",
    "AR Patel": "Axar Patel",
    "V Kohli": "Virat Kohli",
    "RG Sharma": "Rohit Sharma",
    "JJ Bumrah": "Jasprit Bumrah",
    "RA Jadeja": "Ravindra Jadeja",
    "HH Pandya": "Hardik Pandya",
    "KH Pandya": "Krunal Pandya",
    "DA Warner": "David Warner",
    "N Pooran": "Nicholas Pooran",
    "AD Russell": "Andre Russell",
    "VR Iyer": "Venkatesh Iyer",
    "SS Iyer": "Shreyas Iyer",
    "J Little": "Josh Little",
    "N Rana": "Nitish Rana",
    "N Jagadeesan": "Narayan Jagadeesan",
    "CV Varun": "Varun Chakravarthy",
    "SP Narine": "Sunil Narine",
    "WP Saha": "Wriddhiman Saha",
    "V Shankar": "Vijay Shankar",
    "A Manohar": "Abhinav Manohar",
    "DA Miller": "David Miller",
    "LH Ferguson": "Lockie Ferguson",
    "AS Joseph": "Alzarri Joseph",
    "SN Thakur": "Shardul Thakur",
    "B Sai Sudharsan": "Sai Sudharsan",
    "SA Yadav": "Suryakumar Yadav",
    "YS Chahal": "Yuzvendra Chahal",
    "B Kumar": "Bhuvneshwar Kumar",
    "RR Pant": "Rishabh Pant",
    "SV Samson": "Sanju Samson",
    "HV Patel": "Harshal Patel",
    "RD Gaikwad": "Ruturaj Gaikwad",
    "YBK Jaiswal": "Yashasvi Jaiswal",
    "H Klaasen": "Heinrich Klaasen",
    "TM Head": "Travis Head",
    "RM Patidar": "Rajat Patidar",
    "S Dube": "Shivam Dube",
    "JC Buttler": "Jos Buttler",
    "GJ Maxwell": "Glenn Maxwell",
    "CH Gayle": "Chris Gayle",
    "SK Raina": "Suresh Raina",
    "SL Malinga": "Lasith Malinga",
    "KA Pollard": "Kieron Pollard",
    "DJ Bravo": "Dwayne Bravo",
    "F du Plessis": "Faf du Plessis",
    "MS Dhoni": "MS Dhoni",
}


def display_player_name(player_id: str) -> str:
    return PLAYER_DISPLAY_NAMES.get(player_id, player_id)


def canonical_team_name(team: str) -> str:
    return CANONICAL_TEAM.get(team, team)


def resolve_team(query: str | None) -> str | None:
    if not query:
        return None
    q_norm = _norm(query)
    if not q_norm:
        return None
    return TEAM_ALIASES.get(q_norm)


def resolve_venue(query: str | None) -> tuple[str, str] | None:
    """Resolve a spoken venue or city alias to ('venue' | 'city', canonical value)."""
    if not query:
        return None
    q_norm = _norm(query)
    if not q_norm:
        return None
    return VENUE_ALIASES.get(q_norm)


@dataclass(frozen=True)
class ResolutionResult:
    status: Literal["ok", "clarify", "no_data"]
    player_id: str | None = None
    candidates: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def _strip_disambiguator(name: str) -> str:
    return re.sub(r"\s*\(\d+\)\s*$", "", name).strip()


def short_team_name(team: str) -> str:
    return TEAM_SHORT_NAMES.get(team, team)


def spoken_player_name(player_id: str) -> str:
    if player_id in PLAYER_SPOKEN_NAMES:
        return PLAYER_SPOKEN_NAMES[player_id]
    cleaned = _strip_disambiguator(player_id)
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


def _match_against_pool(query_norm: str, pool: list[str], *, allow_fuzzy: bool = True) -> list[str]:
    if not query_norm or not pool:
        return []

    # 1. Exact normalized match
    exact = [p for p in pool if _norm(_strip_disambiguator(p)) == query_norm]
    if exact:
        return sorted(set(exact))

    # Collapse spaced single-letter initials: "r k singh" -> "rk singh"
    q_tokens = query_norm.split()
    collapsed_query = ""
    if len(q_tokens) >= 2 and q_tokens[0].isalpha() and len(q_tokens[0]) == 1:
        lead = []
        rest_idx = 0
        while rest_idx < len(q_tokens) - 1 and len(q_tokens[rest_idx]) == 1:
            lead.append(q_tokens[rest_idx])
            rest_idx += 1
        if len(lead) >= 2:
            collapsed_query = "".join(lead) + " " + " ".join(q_tokens[rest_idx:])
            collapsed_exact = [p for p in pool if _norm(_strip_disambiguator(p)) == collapsed_query]
            if collapsed_exact:
                return sorted(set(collapsed_exact))

    # A nickname must not silently win over two matching surnames.
    surnames = [p for p in pool if _norm(_strip_disambiguator(p)).endswith(" " + query_norm)]
    if len(surnames) > 1:
        return sorted(set(surnames))

    # 2. Spoken alias hit (if target is present in pool)
    pool_set = set(pool)
    alias_target = SPOKEN_ALIASES.get(query_norm)
    if alias_target and alias_target in pool_set:
        return [alias_target]
    if collapsed_query:
        alias_collapsed = SPOKEN_ALIASES.get(collapsed_query)
        if alias_collapsed and alias_collapsed in pool_set:
            return [alias_collapsed]

    # 3. Initial + surname match: "virat kohli" -> "V Kohli", "ravindra jadeja" -> "RA Jadeja"
    if len(q_tokens) >= 2:
        q_first, q_last = q_tokens[0], q_tokens[-1]
        init_matches: list[str] = []
        for candidate in pool:
            c_tokens = _norm(_strip_disambiguator(candidate)).split()
            if len(c_tokens) >= 2 and c_tokens[-1] == q_last:
                c_first = c_tokens[0]
                if c_first == q_first or c_first == q_first[:1]:
                    init_matches.append(candidate)
        if init_matches:
            return sorted(set(init_matches))

    # 4. Exact surname or whole-token match
    token_matches: list[str] = []
    for candidate in pool:
        c_tokens = _norm(_strip_disambiguator(candidate)).split()
        if not c_tokens:
            continue
        if len(q_tokens) == 1 and q_tokens[0] == c_tokens[-1]:
            token_matches.append(candidate)
        elif len(q_tokens) == 1 and q_tokens[0] in c_tokens:
            token_matches.append(candidate)
        elif all(tok in c_tokens for tok in q_tokens):
            token_matches.append(candidate)
    if token_matches:
        return sorted(set(token_matches))

    # 5. Narrow fuzzy match for voice transcription typos (never guesses on short/ambiguous strings)
    if allow_fuzzy and len(query_norm) >= 5:
        alias_pool = {k: v for k, v in SPOKEN_ALIASES.items() if v in pool_set}
        candidate_norms: dict[str, set[str]] = {}
        for p in pool:
            norm_p = _norm(_strip_disambiguator(p))
            candidate_norms.setdefault(norm_p, set()).add(p)
            parts = norm_p.split()
            if len(parts) >= 2 and len(parts[-1]) >= 5:
                candidate_norms.setdefault(parts[-1], set()).add(p)
        for alias, target in alias_pool.items():
            if len(alias) >= 5:
                candidate_norms.setdefault(alias, set()).add(target)

        cutoff = 0.82 if len(pool) <= 35 else 0.86
        close_keys = difflib.get_close_matches(query_norm, list(candidate_norms.keys()), n=4, cutoff=cutoff)
        if close_keys:
            resolved_ids = sorted({pid for key in close_keys for pid in candidate_norms[key]})
            if resolved_ids:
                return resolved_ids

    return []


def resolve_player(
    query: str | None,
    *,
    active_roster: list[str],
    historical_players: list[str],
) -> ResolutionResult:
    """Resolve a spoken name using the active match roster first, then eligible archive players."""
    if not query or not query.strip():
        return ResolutionResult(status="clarify", candidates=[])

    q_norm = _norm(query)
    if not q_norm:
        return ResolutionResult(status="clarify", candidates=[])

    # Check active roster exact/alias/token matches BEFORE fuzzy matching historical players.
    roster_exact = _match_against_pool(q_norm, active_roster, allow_fuzzy=False)
    if len(roster_exact) == 1:
        return ResolutionResult(status="ok", player_id=roster_exact[0])
    if len(roster_exact) > 1:
        return ResolutionResult(status="clarify", candidates=roster_exact[:5])

    hist_exact = _match_against_pool(q_norm, historical_players, allow_fuzzy=False)
    if len(hist_exact) == 1:
        return ResolutionResult(status="ok", player_id=hist_exact[0])
    if len(hist_exact) > 1:
        return ResolutionResult(status="clarify", candidates=hist_exact[:5])

    # Fuzzy fallback for minor speech transcription errors (active roster first).
    roster_fuzzy = _match_against_pool(q_norm, active_roster, allow_fuzzy=True)
    if len(roster_fuzzy) == 1:
        return ResolutionResult(status="ok", player_id=roster_fuzzy[0])
    if len(roster_fuzzy) > 1:
        return ResolutionResult(status="clarify", candidates=roster_fuzzy[:5])

    hist_fuzzy = _match_against_pool(q_norm, historical_players, allow_fuzzy=True)
    if len(hist_fuzzy) == 1:
        return ResolutionResult(status="ok", player_id=hist_fuzzy[0])
    if len(hist_fuzzy) > 1:
        return ResolutionResult(status="clarify", candidates=hist_fuzzy[:5])

    return ResolutionResult(status="no_data")
