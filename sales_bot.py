import discord
from discord.ext import commands, tasks
import json
import os
import re
import datetime as dt
from datetime import datetime, timedelta
from dotenv import load_dotenv

# ─────────────────────────────────────────
#  CONFIGURATION
# ─────────────────────────────────────────
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
MOD_ROLE_NAME = os.getenv("MOD_ROLE_NAME", "Moderator")
PREFIX = "!"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(SCRIPT_DIR, "sales_data.json")
PHONE_FILE = os.path.join(SCRIPT_DIR, "phone_numbers.json")

# Twilio config (optional — bot works without it, SMS features just won't send)
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM_NUMBER = os.getenv("TWILIO_PHONE_NUMBER")

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN not found. Create a .env file with BOT_TOKEN=your_token")

# ─────────────────────────────────────────
#  BOT SETUP
# ─────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix=PREFIX, intents=intents)

# ─────────────────────────────────────────
#  DATE HELPERS
# ─────────────────────────────────────────

def get_today_key():
    return datetime.now().strftime("%Y-%m-%d")

def get_month_prefix():
    return datetime.now().strftime("%Y-%m")

def get_week_start():
    """Week runs Sunday 8pm to next Sunday 8pm.
    If it's Sunday >= 8pm, a new week just started (this Mon-next Sun).
    Otherwise, the current week started last Sunday 8pm (last Mon-this Sun)."""
    now = datetime.now()
    if now.weekday() == 6 and now.hour >= 20:
        # Sunday 8pm+ = new week, starts tomorrow (Monday)
        monday = now + timedelta(days=1)
    else:
        # Current week's Monday
        days_since_monday = now.weekday()
        if now.weekday() == 6:
            # Sunday before 8pm = still last week, Monday was 6 days ago
            days_since_monday = 6
        monday = now - timedelta(days=days_since_monday)
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)

def get_week_dates():
    """Return list of date strings (Mon-Sun) for the current week."""
    monday = get_week_start()
    return [(monday + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]

def get_yesterday_key():
    return (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

def get_last_week_dates():
    """Return date strings for last week (Mon-Sun), based on Sunday 8pm boundary."""
    monday = get_week_start()
    last_monday = monday - timedelta(days=7)
    return [(last_monday + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]

def get_last_month_prefix():
    today = datetime.now()
    first = today.replace(day=1)
    last_month = first - timedelta(days=1)
    return last_month.strftime("%Y-%m")

# ─────────────────────────────────────────
#  DATA HELPERS
# ─────────────────────────────────────────

def load_data():
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r") as f:
        data = json.load(f)
    migrated = migrate_data(data)
    if migrated:
        save_data(data)
    return data

def save_data(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)

def migrate_data(data):
    """Convert old monthly format to new daily format. Returns True if migration occurred."""
    changed = False
    for user_id, user_data in data.items():
        if not isinstance(user_data, dict):
            data[user_id] = {"overall": user_data if isinstance(user_data, (int, float)) else 0, "daily": {}}
            changed = True
        elif "monthly" in user_data and "daily" not in user_data:
            daily = {}
            for month_key, amount in user_data.get("monthly", {}).items():
                if amount > 0:
                    daily[f"{month_key}-01"] = amount
            user_data["daily"] = daily
            del user_data["monthly"]
            changed = True
        elif "daily" not in user_data:
            user_data["daily"] = {}
            changed = True
    return changed

def ensure_user(data, user_id):
    user_id = str(user_id)
    if user_id not in data:
        data[user_id] = {"overall": 0, "daily": {}}
    return data

def add_sale(user_id, amount):
    data = load_data()
    user_id = str(user_id)
    data = ensure_user(data, user_id)
    today = get_today_key()

    data[user_id]["overall"] += amount
    data[user_id]["daily"][today] = data[user_id]["daily"].get(today, 0) + amount

    save_data(data)
    return get_all_totals(data, user_id)

def remove_sale(user_id, amount):
    data = load_data()
    user_id = str(user_id)
    data = ensure_user(data, user_id)
    today = get_today_key()

    data[user_id]["overall"] = max(0, data[user_id]["overall"] - amount)
    data[user_id]["daily"][today] = max(0, data[user_id]["daily"].get(today, 0) - amount)

    save_data(data)
    return get_all_totals(data, user_id)

# ── Query helpers ─────────────────────────

def get_user_daily(data, user_id):
    user_id = str(user_id)
    if user_id not in data:
        return 0
    return data[user_id].get("daily", {}).get(get_today_key(), 0)

def get_user_weekly(data, user_id):
    user_id = str(user_id)
    if user_id not in data:
        return 0
    daily = data[user_id].get("daily", {})
    return sum(daily.get(d, 0) for d in get_week_dates())

def get_user_monthly(data, user_id):
    user_id = str(user_id)
    if user_id not in data:
        return 0
    prefix = get_month_prefix()
    daily = data[user_id].get("daily", {})
    return sum(v for k, v in daily.items() if k.startswith(prefix))

def get_user_overall(data, user_id):
    user_id = str(user_id)
    if user_id not in data:
        return 0
    return data[user_id].get("overall", 0)

def get_all_totals(data, user_id):
    """Return (daily, weekly, monthly, overall) for a user."""
    return (
        get_user_daily(data, user_id),
        get_user_weekly(data, user_id),
        get_user_monthly(data, user_id),
        get_user_overall(data, user_id),
    )

def get_agency_totals(data):
    """Return (daily, weekly, monthly, overall) summed across all users."""
    daily = sum(get_user_daily(data, uid) for uid in data)
    weekly = sum(get_user_weekly(data, uid) for uid in data)
    monthly = sum(get_user_monthly(data, uid) for uid in data)
    overall = sum(get_user_overall(data, uid) for uid in data)
    return daily, weekly, monthly, overall

# ─────────────────────────────────────────
#  PHONE NUMBER HELPERS
# ─────────────────────────────────────────

def load_phones():
    if not os.path.exists(PHONE_FILE):
        return []
    with open(PHONE_FILE, "r") as f:
        return json.load(f).get("numbers", [])

def save_phones(numbers):
    with open(PHONE_FILE, "w") as f:
        json.dump({"numbers": numbers}, f, indent=2)

def validate_phone(number):
    return bool(re.fullmatch(r"\+1\d{10}", number))

# ─────────────────────────────────────────
#  TWILIO SMS HELPERS
# ─────────────────────────────────────────

def send_sms(body_text):
    """Send body_text to all registered phone numbers via Twilio."""
    if not all([TWILIO_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER]):
        print("[SMS] Twilio not configured, skipping.")
        return 0
    numbers = load_phones()
    if not numbers:
        print("[SMS] No phone numbers registered, skipping.")
        return 0

    from twilio.rest import Client
    client = Client(TWILIO_SID, TWILIO_AUTH_TOKEN)
    sent = 0
    for number in numbers:
        try:
            client.messages.create(body=body_text, from_=TWILIO_FROM_NUMBER, to=number)
            print(f"[SMS] Sent to {number}")
            sent += 1
        except Exception as e:
            print(f"[SMS] Failed to send to {number}: {e}")
    return sent

# ── Report generators ─────────────────────

async def get_name(user_id):
    try:
        user = await bot.fetch_user(int(user_id))
        return user.display_name
    except Exception:
        return f"User {user_id}"

def get_name_sync(data, user_id):
    """Sync version for SMS reports — just returns the user ID placeholder."""
    return f"User {user_id}"

def build_rankings(data, getter_fn, top_n=3):
    """Build sorted list of (user_id, total) using the given getter function."""
    totals = []
    for user_id in data:
        total = getter_fn(data, user_id)
        if total > 0:
            totals.append((user_id, total))
    return sorted(totals, key=lambda x: x[1], reverse=True)[:top_n]

def fmt_ranking_line(i, uid, total):
    """Format a single ranking line. Top 3 get medals, rest get plain numbers."""
    medals = ["\U0001f947", "\U0001f948", "\U0001f949"]
    prefix = medals[i] if i < 3 else f"#{i+1}"
    return f"{prefix} User {uid[-4:]} - ${total:,.2f}"

def generate_daily_report(data, use_yesterday=False):
    """Generate daily SMS report text. Top 3."""
    if use_yesterday:
        date_key = get_yesterday_key()
        date_label = (datetime.now() - timedelta(days=1)).strftime("%b %d")
        def getter(d, uid):
            uid = str(uid)
            if uid not in d:
                return 0
            return d[uid].get("daily", {}).get(date_key, 0)
        rankings = build_rankings(data, getter, top_n=3)
        agency = sum(getter(data, uid) for uid in data)
    else:
        date_label = datetime.now().strftime("%b %d")
        rankings = build_rankings(data, get_user_daily, top_n=3)
        agency = sum(get_user_daily(data, uid) for uid in data)

    lines = [f"DAILY SALES REPORT ({date_label})"]
    for i, (uid, total) in enumerate(rankings):
        lines.append(fmt_ranking_line(i, uid, total))
    if not rankings:
        lines.append("No sales recorded.")
    lines.append(f"\nAgency Total: ${agency:,.2f}")
    return "\n".join(lines)

def generate_weekly_report(data):
    """Generate weekly SMS report text. Top 5."""
    week_dates = get_last_week_dates()
    start = (datetime.now() - timedelta(days=datetime.now().weekday() + 7)).strftime("%b %d")
    end = (datetime.now() - timedelta(days=datetime.now().weekday() + 1)).strftime("%b %d")

    def getter(d, uid):
        uid = str(uid)
        if uid not in d:
            return 0
        daily = d[uid].get("daily", {})
        return sum(daily.get(day, 0) for day in week_dates)

    rankings = build_rankings(data, getter, top_n=5)
    agency = sum(getter(data, uid) for uid in data)

    lines = [f"WEEKLY SALES REPORT ({start} - {end})"]
    for i, (uid, total) in enumerate(rankings):
        lines.append(fmt_ranking_line(i, uid, total))
    if not rankings:
        lines.append("No sales recorded.")
    lines.append(f"\nAgency Total: ${agency:,.2f}")
    return "\n".join(lines)

def generate_monthly_report(data):
    """Generate monthly SMS report text. Top 10."""
    prefix = get_last_month_prefix()
    month_label = datetime.strptime(prefix, "%Y-%m").strftime("%B %Y")

    def getter(d, uid):
        uid = str(uid)
        if uid not in d:
            return 0
        daily = d[uid].get("daily", {})
        return sum(v for k, v in daily.items() if k.startswith(prefix))

    rankings = build_rankings(data, getter, top_n=10)
    agency = sum(getter(data, uid) for uid in data)

    lines = [f"MONTHLY SALES REPORT ({month_label})"]
    for i, (uid, total) in enumerate(rankings):
        lines.append(fmt_ranking_line(i, uid, total))
    if not rankings:
        lines.append("No sales recorded.")
    lines.append(f"\nAgency Total: ${agency:,.2f}")
    return "\n".join(lines)

def generate_full_report(data):
    """Generate a combined report for !textnow. Daily=top3, Weekly=top5, Monthly=top10."""
    today_label = datetime.now().strftime("%b %d, %Y")
    d_rankings = build_rankings(data, get_user_daily, top_n=3)
    w_rankings = build_rankings(data, get_user_weekly, top_n=5)
    m_rankings = build_rankings(data, get_user_monthly, top_n=10)
    d_total, w_total, m_total, o_total = get_agency_totals(data)

    def fmt_rankings(rankings):
        if not rankings:
            return "  No sales recorded."
        return "\n".join(f"  {fmt_ranking_line(i, uid, total)}" for i, (uid, total) in enumerate(rankings))

    return (
        f"SALES REPORT ({today_label})\n\n"
        f"TODAY (${d_total:,.2f}):\n{fmt_rankings(d_rankings)}\n\n"
        f"THIS WEEK (${w_total:,.2f}):\n{fmt_rankings(w_rankings)}\n\n"
        f"THIS MONTH (${m_total:,.2f}):\n{fmt_rankings(m_rankings)}\n\n"
        f"ALL-TIME AGENCY TOTAL: ${o_total:,.2f}"
    )

# ─────────────────────────────────────────
#  ROLE CHECK
# ─────────────────────────────────────────

def is_mod():
    async def predicate(ctx):
        if ctx.author.guild_permissions.administrator:
            return True
        mod_role = discord.utils.get(ctx.guild.roles, name=MOD_ROLE_NAME)
        if mod_role and mod_role in ctx.author.roles:
            return True
        raise commands.MissingRole(MOD_ROLE_NAME)
    return commands.check(predicate)

# ─────────────────────────────────────────
#  FORMATTING HELPERS
# ─────────────────────────────────────────

def totals_text(daily, weekly, monthly, overall):
    return (
        f"Today: **${daily:,.2f}**\n"
        f"This Week: **${weekly:,.2f}**\n"
        f"This Month: **${monthly:,.2f}**\n"
        f"All-Time: **${overall:,.2f}**"
    )

def totals_embed(title, daily, weekly, monthly, overall, color=0x1A6BB5):
    embed = discord.Embed(title=title, color=color)
    embed.add_field(name="Today", value=f"${daily:,.2f}", inline=True)
    embed.add_field(name="This Week", value=f"${weekly:,.2f}", inline=True)
    embed.add_field(name="This Month", value=f"${monthly:,.2f}", inline=True)
    embed.add_field(name="All-Time", value=f"${overall:,.2f}", inline=True)
    return embed

async def leaderboard_embed(title, data, getter_fn, color=0x1A6BB5):
    totals = []
    for user_id in data:
        total = getter_fn(data, user_id)
        if total > 0:
            totals.append((user_id, total))
    sorted_sales = sorted(totals, key=lambda x: x[1], reverse=True)[:10]

    embed = discord.Embed(title=title, color=color)
    medals = ["\U0001f947", "\U0001f948", "\U0001f949"]

    if not sorted_sales:
        embed.description = "No sales recorded yet!"
        return embed

    for i, (user_id, total) in enumerate(sorted_sales):
        medal = medals[i] if i < 3 else f"#{i+1}"
        name = await get_name(user_id)
        embed.add_field(name=f"{medal} {name}", value=f"${total:,.2f}", inline=False)
    return embed

# ─────────────────────────────────────────
#  MEMBER/AMOUNT PARSER (for mod commands)
# ─────────────────────────────────────────

def parse_member_and_amount(message):
    if not message.mentions:
        return None, None
    member = message.mentions[0]
    text = message.content
    match = re.search(r"\$?([0-9,]+(?:\.[0-9]{1,2})?)\s*$", text)
    if not match:
        return member, None
    amount = float(match.group(1).replace(",", ""))
    return member, amount

# ─────────────────────────────────────────
#  EVENTS
# ─────────────────────────────────────────

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} -- Sales Tracker V2 is live!")
    if not midnight_reports.is_running():
        midnight_reports.start()
    if not sunday_weekly_report.is_running():
        sunday_weekly_report.start()

@bot.event
async def on_message(message):
    if message.author.bot:
        return

    match = re.fullmatch(r"\$([0-9,]+(?:\.[0-9]{1,2})?)", message.content.strip())
    if match:
        amount_str = match.group(1).replace(",", "")
        amount = float(amount_str)
        if amount > 0:
            daily, weekly, monthly, overall = add_sale(message.author.id, amount)
            await message.reply(
                f"**${amount:,.2f}** added!\n{totals_text(daily, weekly, monthly, overall)}"
            )

    await bot.process_commands(message)

# ─────────────────────────────────────────
#  USER COMMANDS
# ─────────────────────────────────────────

@bot.command(name="sale", help="Log a sale. Usage: !sale 1234")
async def sale(ctx, amount: float):
    if amount <= 0:
        await ctx.send("Amount must be greater than zero.")
        return

    daily, weekly, monthly, overall = add_sale(ctx.author.id, amount)
    await ctx.send(
        f"**${amount:,.2f}** added for {ctx.author.mention}!\n"
        f"{totals_text(daily, weekly, monthly, overall)}"
    )

@bot.command(name="mytotal", help="Check your personal sales totals.")
async def mytotal(ctx):
    data = load_data()
    user_id = str(ctx.author.id)

    if user_id not in data:
        await ctx.send(f"{ctx.author.mention} you have no sales logged yet!")
        return

    daily, weekly, monthly, overall = get_all_totals(data, user_id)
    embed = totals_embed(f"{ctx.author.display_name}'s Sales", daily, weekly, monthly, overall)
    await ctx.send(embed=embed)

@bot.command(name="daily", aliases=["dailylb"], help="Today's sales leaderboard.")
async def daily_lb(ctx):
    data = load_data()
    today_name = datetime.now().strftime("%B %d, %Y")
    embed = await leaderboard_embed(f"Daily Sales - {today_name}", data, get_user_daily)
    await ctx.send(embed=embed)

@bot.command(name="weekly", aliases=["weeklylb"], help="This week's sales leaderboard.")
async def weekly_lb(ctx):
    data = load_data()
    monday = datetime.now() - timedelta(days=datetime.now().weekday())
    sunday = monday + timedelta(days=6)
    label = f"{monday.strftime('%b %d')} - {sunday.strftime('%b %d')}"
    embed = await leaderboard_embed(f"Weekly Sales - {label}", data, get_user_weekly)
    await ctx.send(embed=embed)

@bot.command(name="monthlylb", help="This month's sales leaderboard.")
async def monthlylb(ctx):
    data = load_data()
    month_name = datetime.now().strftime("%B %Y")
    embed = await leaderboard_embed(f"{month_name} Sales", data, get_user_monthly)
    await ctx.send(embed=embed)

@bot.command(name="leaderboard", aliases=["lb"], help="All-time sales leaderboard.")
async def leaderboard_cmd(ctx):
    data = load_data()
    embed = await leaderboard_embed("All-Time Sales Leaderboard", data, get_user_overall)
    await ctx.send(embed=embed)

@bot.command(name="agency", help="Agency-wide totals across all time periods.")
async def agency(ctx):
    data = load_data()
    daily, weekly, monthly, overall = get_agency_totals(data)
    embed = totals_embed("Agency Sales Totals", daily, weekly, monthly, overall, color=0x2ECC71)
    await ctx.send(embed=embed)

# ─────────────────────────────────────────
#  MODERATOR COMMANDS
# ─────────────────────────────────────────

@bot.command(name="addsale", help="Mod: add a sale for someone. Usage: !addsale @user 500")
@is_mod()
async def addsale(ctx, *, args: str = None):
    member, amount = parse_member_and_amount(ctx.message)
    if not member:
        await ctx.send("Usage: `!addsale @user 500`")
        return
    if amount is None or amount <= 0:
        await ctx.send("Usage: `!addsale @user 500` -- mention a user and enter a valid amount.")
        return

    daily, weekly, monthly, overall = add_sale(member.id, amount)
    await ctx.send(
        f"**${amount:,.2f}** added for {member.mention} (by {ctx.author.mention})\n"
        f"{totals_text(daily, weekly, monthly, overall)}"
    )

@bot.command(name="removesale", help="Mod: remove/subtract from a user's sales. Usage: !removesale @user 200")
@is_mod()
async def removesale(ctx, *, args: str = None):
    member, amount = parse_member_and_amount(ctx.message)
    if not member:
        await ctx.send("Usage: `!removesale @user 200`")
        return
    if amount is None or amount <= 0:
        await ctx.send("Usage: `!removesale @user 200` -- mention a user and enter a valid amount.")
        return

    daily, weekly, monthly, overall = remove_sale(member.id, amount)
    await ctx.send(
        f"**${amount:,.2f}** removed from {member.mention} (by {ctx.author.mention})\n"
        f"{totals_text(daily, weekly, monthly, overall)}"
    )

@bot.command(name="check", help="Mod: check anyone's sales. Usage: !check @user")
@is_mod()
async def check(ctx, *, args: str = None):
    if not ctx.message.mentions:
        await ctx.send("Usage: `!check @user`")
        return
    member = ctx.message.mentions[0]
    data = load_data()
    user_id = str(member.id)

    if user_id not in data:
        await ctx.send(f"{member.mention} has no sales logged yet!")
        return

    daily, weekly, monthly, overall = get_all_totals(data, user_id)
    embed = totals_embed(f"{member.display_name}'s Sales", daily, weekly, monthly, overall)
    embed.set_footer(text=f"Checked by {ctx.author.display_name}")
    await ctx.send(embed=embed)

# ─────────────────────────────────────────
#  ADMIN COMMANDS
# ─────────────────────────────────────────

@bot.command(name="resetuser", help="Admin: reset a user's sales.")
@commands.has_permissions(administrator=True)
async def resetuser(ctx, *, args: str = None):
    if not ctx.message.mentions:
        await ctx.send("Usage: `!resetuser @user`")
        return
    member = ctx.message.mentions[0]
    data = load_data()
    user_id = str(member.id)
    if user_id in data:
        del data[user_id]
        save_data(data)
        await ctx.send(f"{member.mention}'s sales have been reset.")
    else:
        await ctx.send(f"{member.mention} has no sales data.")

@bot.command(name="resetday", help="Admin: reset today's sales for everyone.")
@commands.has_permissions(administrator=True)
async def resetday(ctx):
    data = load_data()
    today = get_today_key()
    for user_id in data:
        daily = data[user_id].get("daily", {})
        if today in daily:
            data[user_id]["overall"] = max(0, data[user_id]["overall"] - daily[today])
            del daily[today]
    save_data(data)
    await ctx.send("Today's sales have been reset for everyone!")

@bot.command(name="resetmonth", help="Admin: reset this month's sales for everyone.")
@commands.has_permissions(administrator=True)
async def resetmonth(ctx):
    data = load_data()
    prefix = get_month_prefix()
    for user_id in data:
        daily = data[user_id].get("daily", {})
        keys_to_remove = [k for k in daily if k.startswith(prefix)]
        for k in keys_to_remove:
            data[user_id]["overall"] = max(0, data[user_id]["overall"] - daily[k])
            del daily[k]
    save_data(data)
    await ctx.send("This month's sales have been reset for everyone!")

@bot.command(name="resetall", help="Admin: reset ALL sales data.")
@commands.has_permissions(administrator=True)
async def resetall(ctx):
    save_data({})
    await ctx.send("All sales data has been reset.")

@bot.command(name="setmodrole", help="Admin: change the moderator role name.")
@commands.has_permissions(administrator=True)
async def setmodrole(ctx, *, role_name: str):
    global MOD_ROLE_NAME
    role = discord.utils.get(ctx.guild.roles, name=role_name)
    if not role:
        await ctx.send(f"Role **{role_name}** not found in this server.")
        return
    MOD_ROLE_NAME = role_name
    await ctx.send(f"Moderator role set to **{role_name}**.")

# ── Phone Management ──────────────────────

@bot.command(name="addphone", help="Admin: add a phone number for SMS reports.")
@commands.has_permissions(administrator=True)
async def addphone(ctx, number: str):
    number = number.replace(" ", "").replace("(", "").replace(")", "").replace("-", "")
    if not validate_phone(number):
        await ctx.send("Invalid phone number. Use format: `+17631234567`")
        return
    phones = load_phones()
    if number in phones:
        await ctx.send(f"**{number}** is already registered.")
        return
    phones.append(number)
    save_phones(phones)
    await ctx.send(f"**{number}** added for SMS reports.")

@bot.command(name="removephone", help="Admin: remove a phone number from SMS reports.")
@commands.has_permissions(administrator=True)
async def removephone(ctx, number: str):
    number = number.replace(" ", "").replace("(", "").replace(")", "").replace("-", "")
    phones = load_phones()
    if number not in phones:
        await ctx.send(f"**{number}** is not registered.")
        return
    phones.remove(number)
    save_phones(phones)
    await ctx.send(f"**{number}** removed from SMS reports.")

@bot.command(name="listphones", help="Admin: list all registered phone numbers.")
@commands.has_permissions(administrator=True)
async def listphones(ctx):
    phones = load_phones()
    if not phones:
        await ctx.send("No phone numbers registered. Use `!addphone +1XXXXXXXXXX` to add one.")
        return
    lines = [f"**Registered Phone Numbers ({len(phones)}):**"]
    for p in phones:
        lines.append(f"  {p}")
    await ctx.send("\n".join(lines))

@bot.command(name="textnow", help="Admin: manually send SMS report to all registered numbers.")
@commands.has_permissions(administrator=True)
async def textnow(ctx):
    data = load_data()
    report = generate_full_report(data)
    sent = send_sms(report)
    if sent > 0:
        await ctx.send(f"Report sent to **{sent}** number(s).")
    else:
        await ctx.send("No texts sent. Check that Twilio is configured and phone numbers are registered.")

# ─────────────────────────────────────────
#  SCHEDULED TASKS
# ─────────────────────────────────────────

@tasks.loop(time=dt.time(hour=0, minute=0))
async def midnight_reports():
    """Fires at midnight daily. Sends daily report, and monthly on the 1st."""
    data = load_data()

    # Daily report (for yesterday since it just became midnight)
    report = generate_daily_report(data, use_yesterday=True)
    send_sms(report)

    # 1st of month = last month just ended
    now = datetime.now()
    if now.day == 1:
        report = generate_monthly_report(data)
        send_sms(report)

@tasks.loop(time=dt.time(hour=20, minute=0))
async def sunday_weekly_report():
    """Fires at 8pm daily, but only sends weekly report on Sundays."""
    if datetime.now().weekday() != 6:  # 6 = Sunday
        return
    data = load_data()
    report = generate_weekly_report(data)
    send_sms(report)

# ─────────────────────────────────────────
#  ERROR HANDLING
# ─────────────────────────────────────────

@sale.error
async def sale_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send("Usage: `!sale 1234` or just type `$1234` in chat.")
    elif isinstance(error, commands.BadArgument):
        await ctx.send("Please enter a valid number. Example: `!sale 500`")

@addsale.error
async def addsale_error(ctx, error):
    if isinstance(error, (commands.MissingRole, commands.CheckFailure)):
        await ctx.send(f"You need the **{MOD_ROLE_NAME}** role or Administrator permissions.")
    elif isinstance(error, commands.BadArgument):
        await ctx.send("Usage: `!addsale @user 500`")
    else:
        print(f"[ERROR] addsale: {error}")
        await ctx.send(f"Something went wrong: {error}")

@removesale.error
async def removesale_error(ctx, error):
    if isinstance(error, (commands.MissingRole, commands.CheckFailure)):
        await ctx.send(f"You need the **{MOD_ROLE_NAME}** role or Administrator permissions.")
    elif isinstance(error, commands.BadArgument):
        await ctx.send("Usage: `!removesale @user 200`")
    else:
        print(f"[ERROR] removesale: {error}")
        await ctx.send(f"Something went wrong: {error}")

@check.error
async def check_error(ctx, error):
    if isinstance(error, (commands.MissingRole, commands.CheckFailure)):
        await ctx.send(f"You need the **{MOD_ROLE_NAME}** role or Administrator permissions.")
    else:
        print(f"[ERROR] check: {error}")
        await ctx.send(f"Something went wrong: {error}")

@resetuser.error
@resetday.error
@resetmonth.error
@resetall.error
@setmodrole.error
async def admin_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("You need **Administrator** permissions to use this command.")
    else:
        print(f"[ERROR] admin command: {error}")
        await ctx.send(f"Something went wrong: {error}")

@addphone.error
@removephone.error
@listphones.error
@textnow.error
async def phone_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("You need **Administrator** permissions to use this command.")
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send("Usage: `!addphone +17631234567`")
    else:
        print(f"[ERROR] phone command: {error}")
        await ctx.send(f"Something went wrong: {error}")

# ─────────────────────────────────────────
#  RUN THE BOT
# ─────────────────────────────────────────
bot.run(BOT_TOKEN)
