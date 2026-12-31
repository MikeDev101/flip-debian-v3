# Power, boot and battery — hand acceptance

Needs: the charger and cable; a computer USB port; time for a full charge and an overnight standby; the phone
below 20 % for the low-battery lines. Signed: date, build, initials.

## Power menu
| # | do | must | signed |
|---|---|---|---|
| 1 | Hold End at Home | Power: Screen off, Restart, Power off; the first focused | |
| 2 | Hold End while writing a message | the Power menu; Back returns to the draft with its text | |
| 3 | Back in the Power menu | it closes; nothing happened | |
| 4 | Screen off | the screen goes off at once; a key wakes it where you were | |
| 5 | Power off | asked once; "Powering off..."; off within ten seconds | |
| 6 | Restart | asked once ("Restart phone?"); "Restarting..."; boot animation; Home within 25 s | |
| 7 | Press keys repeatedly during "Powering off..." | nothing else happens | |
| 8 | Over the cable: `pkill -x flip-ui` (flip-session starts it again, as tools/flip-deploy.sh does) | the screen returns within a few seconds; a call or download in progress is not lost | |
| 9 | Hold End during a call | the Power menu; the call continues | |

## Boot
| # | do | must | signed |
|---|---|---|---|
| 10 | Hold End on a switched-off phone | a sign of life within two seconds; boot animation; Home within 25 s | |
| 11 | First minute after boot | right time; signal within a minute; no error notice | |
| 12 | Boot with no SIM | "No SIM"; everything else works | |
| 13 | Boot near a saved Wi-Fi network | joins by itself | |
| 14 | Boot with the lid closed, then open it | outer clock while closed; Home on opening | |
| 15 | Remove the battery while in use, then power on | boots normally; messages, contacts and settings intact | |
| 16 | Reboot ten times in a row | every boot reaches Home | |

## Charging
| # | do | must | signed |
|---|---|---|---|
| 17 | Plug in the charger at Home | the charge symbol in the status bar within five seconds; the screen wakes | |
| 18 | Unplug it | the symbol goes | |
| 19 | Lid closed, plug in | the outer display shows the charge symbol and level | |
| 20 | Settings > System > Battery while charging for half an hour | "Charging"; the level rises | |
| 21 | Charge to full | 100 %; "Full" | |
| 22 | Plug the charger into a switched-off phone | a charging screen with the level; the phone does not start up fully | |
| 23 | Plug into a computer | it charges | |

## Battery
| # | do | must | signed |
|---|---|---|---|
| 24 | Watch the status bar symbol at about 90, 50, 20 and 5 % | the symbol steps down with the number | |
| 25 | Run below 15 %, then 5 % | a low-battery warning at each, once | |
| 26 | Run the battery to empty | the phone says it is shutting down and powers off cleanly; it boots normally once charged | |
| 27 | Overnight, eight hours, screen off, SIM in | uses no more than 8 % | |
| 28 | Right after boot | the level shows a real number from the first second, never "-1%" | |
| 29 | Reboot and compare the level | within 2 % of before | |
