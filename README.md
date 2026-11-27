# Explore Azeroth Forever
This repository contains a script that can generate a list of map coordinates required
to receive credit for the Explore Azeroth legacy challenge in WoW Forever. The script
and workflow were vibe-coded. This readme was written by a human.

If you just want to see the table of regions and their coordinates to get the achievement,
you can find that here: [explore_azeroth.md](output/1.60.1.71139/explore_azeroth.md)

## Data
You are welcome to use the data from this repository however you like (e.g. on a
guide on another website, or in an addon). If there are errors in the data, please
create an issue or pull request.

## Running locally
If you want to re-run the script to generate new data for a fresh build, you can
run it as follows:

```bash
python run.py                                # latest wowf build
python run.py --build 1.60.1.71139           # specific build
python run.py --zone "Eastern Plaguelands"   # limit to one zone
```
