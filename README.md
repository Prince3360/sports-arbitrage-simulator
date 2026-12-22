# sports-arbitrage-simulator
Proof-of-concept sports arbitrage calculator using multiple sportsbook odds. Simulation only— DO NOT use for real betting.

Starting off with this, DO NOT gamble or sports bet under any circumstance. This project was not built for that and is just a proof of concept. I do not accept any liability for any losses or anything else as written in the license.

This simulator uses the Propline API. This is primarily because propline is an api that provides the most free requests with just an email. Propline primarily only uses american sportsbooks.

To use this project (If you do not want to use a live api key and just want to test out the math. Make sure the snapshots_example file is in the folder, or you'll get an error.)
1. Clone the repo:
   ```bash
   git clone https://github.com/Prince3360/sports-arbitrage-simulator
   ```
   
   ```bash
   cd sports-arbitrage-simulator
   ```
   
1. Run the script:
   ```bash
   python arbitrage-simulator-v2.py
   ```
   It will load `propline_odds_snapshots.example.json` and print any opportunities that match your thresholds.

## Running with a Live PropLine API Key

1. Copy `secrets.example.json` to `secrets.json` (which is gitignored) and add your key:
   ```json
   {
     "prop_line_api_key": "YOUR_PROPLINE_API_KEY"
   }
   ```
   Alternatively, set the `PROP_LINE_API_KEY` environment variable:
   ```powershell
   $env:PROP_LINE_API_KEY="YOUR_PROPLINE_API_KEY"
   ```
2. Set `USE_LIVE_API = True` in `arbitrage-simulator-v2.py` and run it.
   

# EXPLANATION

## What is arbitrage?
Arbitrage works in multiple ways across sportsbooks and stocks. Its a concept where a user tries to either buy an asset at a certain price and sell it at a higher price in a different market. This works in stocks, but for this project, we use sportsbooks. For sportsbooks, arbitrage is basically trying to get the implied probability of an event under 100 so that the event remains profitable no matter which team wins.

## Explanation of odds and house edge
Sportsbooks use a concept called "vig", also known as the house edge. Typically what this means is that for an event, lets say Team A vs Team B, you have two odds
2.0 and 2.0 (As 2.0 is 1/2.0 which is 0.5 aka 50%)
This would imply that both teams have a 50% chance of winning. This would be a fair bet with no vig. However, sportsbooks add vig and so you end up getting probabilities like 
1.95 and 1.95 (which would be 0.5128 + 0.5128 = 1.0256), which implies a 102% probability of this event occuring. How can a event have a 102% implied probability of occuring? It can't. That extra ~2.56% is the house edge and makes it so that in a large number of bets and on a large scale, no matter which team wins, the house makes profit no matter what. 

The concept is that we use this same concept against the sportsbook or the house. We try to get the implied probability of the event below 100% by using two seperate sportsbooks, which would mean that if you tweaked your bets correctly, you could make profit no matter which team wins. This is the concept that my simulator uses and tries to calculate for.

A lot of this code is just API calls to get the sportsbook odds across multiple games for each book possible. If we maximise the number of sportsbooks for an event, we could find an odds discrepency where 2 sportsbooks see an event differently and provide far off, sharper odds that can help us arbitrage bet.

The API we use gives sportsbook odds in american odds, (+200 or -150). This is complicated to understand so we convert it to decimal odds like before, like 1.5 or 3.2, etc.

This simulator also provides a weight variable, which basically means that you can weight the stake towards the favorite to make maximum profit if the favorite wins and to break even if the underdog of the event wins. If the weight is at 0.5, it will calculate to make equal profit no matter who wins. You can tweak your budget, max implied probability you want (which means that if you put down 0.99, it will find events that have an implied percentage lesser than 99%). I set it at 1.00 or 0.99, so 100% or 99% implied probability.


## The Math Behind the Simulator

### 1. American-to-Decimal Odds Conversion
Converts any incoming bookmaker price $a$ into decimal odds $o$:

$$
o = \begin{cases} 1 + \dfrac{100}{|a|}, & a \le -100 \\ 1 + \dfrac{a}{100}, & a \ge 100 \\ a, & a > 1.0 \end{cases}
$$

- $a$ — Raw input price (American moneyline format when $|a| \ge 100$, or decimal format when $1.0 < a < 100$).
- $o$ — Converted decimal odds (total payout multiplier per unit staked, including the original stake).

### 2. Implied Probability
Measures the win probability implied by the best available decimal odds for outcome $i$:

$$
p_i = \frac{1}{o_i}
$$

- $i$ — Outcome index ($i \in \{1, 2\}$ for 2-way markets, or $i \in \{1, 2, 3\}$ for 3-way markets including Draw).
- $o_i$ — Highest available decimal odds for outcome $i$ across all eligible bookmakers.
- $p_i$ — Implied probability of outcome $i$.

### 3. Total Implied Probability & Arbitrage Check
Sums the best implied probabilities across all outcomes in the market:

$$
P = \sum_{i} p_i = \sum_{i} \frac{1}{o_i}
$$

- $P$ — Total implied probability (displayed as $P \times 100\%$).
- $P < 1.0$ — **True arbitrage** (positive net profit is possible before rounding).
- $P \ge 1.0$ — **No guaranteed arbitrage** (bookmaker vig remains).
- An event is displayed only when $P < P_{\max}$, where $P_{\max}$ is `MAX_IMPLIED_PROB`.

### 4. Equal-Profit Stake Allocation (3-Way or Non-Arb Markets)
Splits the total budget proportionally so every outcome produces the same gross payout:

$$
s_i = B \cdot \frac{p_i}{P}
$$

- $B$ — Total budget allocated to the match (`TOTAL_BUDGET_INR`).
- $s_i$ — Unrounded stake placed on outcome $i$.

### 5. Favorite-Weighted Stake Allocation (2-Way True Arbitrage)
When $P < 1.0$ in a 2-way market, profit can be shifted from the underdog to the favorite:

- $o_{\text{fav}} = \min(o_1, o_2)$ — Decimal odds of the favorite.
- $o_{\text{dog}} = \max(o_1, o_2)$ — Decimal odds of the underdog.
- $w \in [0.5, 1.0]$ — Favorite weight (`FAVORITE_WEIGHT`).

First compute the baseline equal profit and scale the underdog's target profit:

$$
G_{\text{eq}} = \frac{B}{P} - B, \qquad G_{\text{dog}} = G_{\text{eq}} \cdot 2(1 - w)
$$

- $G_{\text{eq}}$ — Equal profit made on either outcome at $w = 0.5$.
- $G_{\text{dog}}$ — Target net profit if the underdog wins ($0$ at $w = 1.0$).

Then solve for the unrounded stakes:

$$
s_{\text{dog}} = \min\!\left(B,\; \frac{B + G_{\text{dog}}}{o_{\text{dog}}}\right), \qquad s_{\text{fav}} = B - s_{\text{dog}}
$$

- $s_{\text{dog}}$ — Unrounded stake on the underdog.
- $s_{\text{fav}}$ — Unrounded stake on the favorite.

### 6. Profit and ROI
Compute the total committed capital, net profit per outcome, minimum profit, and return on investment:

$$
I = \sum_{i} s_i, \qquad \pi_i = s_i \cdot o_i - I
$$

$$
G_{\min} = \min_{i}(\pi_i), \qquad \text{ROI (\%)} = \frac{G_{\min}}{I} \times 100
$$

- $s_i$ — Stake placed on outcome $i$.
- $I$ — Total committed capital across all outcomes (`invested`).
- $o_i$ — Best available decimal odds for outcome $i$.
- $\pi_i$ — Net profit (or loss, if negative) if outcome $i$ wins (`net`).
- $G_{\min}$ — Worst-case (minimum) net profit across all outcomes (`min_profit`).
- $\text{ROI (\%)}$ — Return on investment, expressing $G_{\min}$ as a percentage of $I$ (`roi_pct`).
