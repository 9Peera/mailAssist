# MailAssist - meeting invitations
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import calendar
import datetime
import re
import time

from . import mime


def _lines(text):
	return re.sub(r"\r?\n[ \t]", "", text).replace("\r\n", "\n").split("\n")


def _split(line):
	"""NAME;PARAM=x:value -> (NAME, {PARAM: x}, value). Colons inside quotes do not count."""
	m = re.match(r'^([\w-]+)((?:;[\w-]+=(?:"[^"]*"|[^:;"]*)(?:,(?:"[^"]*"|[^:;"]*))*)*):(.*)$', line)
	if not m:
		return None
	params = {k.upper(): v.strip('"') for k, v in re.findall(r';([\w-]+)=("[^"]*"|[^;]*)', m.group(2))}
	return m.group(1).upper(), params, m.group(3)


def _text(value):
	return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value).strip()


def _offset(value):
	m = re.match(r"([+-])(\d\d)(\d\d)", value or "")
	return (1 if m.group(1) == "+" else -1) * (int(m.group(2)) * 3600 + int(m.group(3)) * 60) if m else 0


def _change(rule, start, year):
	"""When a VTIMEZONE part begins in that year (yearly BYMONTH/BYDAY rules, the only kind in use)."""
	month = re.search(r"BYMONTH=(\d+)", rule)
	day = re.search(r"BYDAY=(-?\d)(\w\w)", rule)
	if not month or not day:
		return None
	n, weekday = int(day.group(1)), ("MO", "TU", "WE", "TH", "FR", "SA", "SU").index(day.group(2))
	days = [d for d in range(1, calendar.monthrange(year, int(month.group(1)))[1] + 1)
		if datetime.date(year, int(month.group(1)), d).weekday() == weekday]
	pick = days[n if n < 0 else n - 1]
	return datetime.datetime(year, int(month.group(1)), pick, int(start[9:11] or 0), int(start[11:13] or 0))


def _zoneOffset(parts, when):
	"""UTC offset in seconds for local time when, or None."""
	if not parts:
		return None
	if len({p["to"] for p in parts}) == 1:
		return parts[0]["to"]
	changes = []
	for year in (when.year - 1, when.year):
		for p in parts:
			at = _change(p["rule"], p["start"], year) if p["rule"] else None
			if at:
				changes.append((at, p["to"]))
	past = [c for c in changes if c[0] <= when]
	return max(past)[1] if past else None


class Invite:
	"""method, summary, start, end (timestamps), allDay, zone, location, organizer, status, uid"""


def _when(params, value, zones):
	"""(timestamp or None, all day, name of a time zone that could not be resolved)"""
	m = re.match(r"(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)(\d\d)?(Z)?)?", value)
	if not m:
		return None, False, ""
	when = datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0), int(m.group(5) or 0))
	if m.group(4) is None:
		return time.mktime(when.timetuple()), True, ""
	if m.group(7):
		return calendar.timegm(when.timetuple()), False, ""
	zone = params.get("TZID", "")
	offset = _zoneOffset(zones.get(zone), when)
	if offset is not None:
		return calendar.timegm(when.timetuple()) - offset, False, ""
	return time.mktime((when.year, when.month, when.day, when.hour, when.minute, 0, 0, 0, -1)), False, zone


def parse(text):
	"""First event of an iCalendar text, or None."""
	zones, zone, part, event, depth = {}, None, None, None, []
	method = ""
	for line in _lines(text):
		item = _split(line)
		if not item:
			continue
		name, params, value = item
		if name == "BEGIN":
			depth.append(value.upper())
			if value.upper() == "VTIMEZONE":
				zone = []
				zoneName = ""
			elif value.upper() in ("STANDARD", "DAYLIGHT") and zone is not None:
				part = {"to": 0, "rule": "", "start": ""}
				zone.append(part)
			elif value.upper() == "VEVENT" and event is None:
				event = []
		elif name == "END":
			if value.upper() == "VTIMEZONE" and zone is not None:
				zones[zoneName] = zone
				zone = None
			if depth:
				depth.pop()
			if value.upper() == "VEVENT":
				break
		elif depth and depth[-1] == "VEVENT":
			event.append((name, params, value))
		elif depth and depth[-1] in ("STANDARD", "DAYLIGHT") and part is not None:
			if name == "TZOFFSETTO":
				part["to"] = _offset(value)
			elif name == "RRULE":
				part["rule"] = value
			elif name == "DTSTART":
				part["start"] = value
		elif name == "TZID" and zone is not None:
			zoneName = value
		elif name == "METHOD":
			method = value.upper()
	if not event:
		return None
	first = {}
	for name, params, value in event:
		first.setdefault(name, (params, value))
	if "UID" not in first or "DTSTART" not in first:
		return None
	inv = Invite()
	inv.method, inv.zones, inv.first = method, zones, first
	try:
		inv.start, inv.allDay, inv.zone = _when(*first["DTSTART"], zones)
		inv.end = _when(*first["DTEND"], zones)[0] if "DTEND" in first else None
	except (ValueError, OverflowError):
		return None
	inv.uid = first["UID"][1]
	inv.summary = _text(first.get("SUMMARY", ({}, ""))[1])
	inv.location = _text(first.get("LOCATION", ({}, ""))[1])
	inv.repeats = "RRULE" in first
	inv.cancelled = method == "CANCEL" or first.get("STATUS", ({}, ""))[1].upper() == "CANCELLED"
	params, value = first.get("ORGANIZER", ({}, ""))
	inv.organizer = (mime.decodeHeader(params.get("CN", "")), re.sub(r"^mailto:", "", value, flags=re.I))
	inv.canReply = method == "REQUEST" and not inv.cancelled and "@" in inv.organizer[1]
	return inv


ANSWERS = {"ACCEPTED": "Accepted", "TENTATIVE": "Tentative", "DECLINED": "Declined"}


def _fold(line):
	out, cur = [], b""
	for ch in line:
		b = ch.encode("utf-8")
		if len(cur) + len(b) > 73:
			out.append(cur)
			cur = b" "
		cur += b
	out.append(cur)
	return b"\r\n".join(out).decode("utf-8")


def reply(inv, account, answer, note=""):
	"""Message with the iTIP answer that Outlook, Gmail and others understand."""
	def original(name):
		params, value = inv.first[name]
		return name + "".join(';%s=%s' % (k, '"%s"' % v if re.search("[:;,]", v) else v) for k, v in params.items()) + ":" + value
	lines = ["BEGIN:VCALENDAR", "PRODID:-//MailAssist//NVDA//EN", "VERSION:2.0", "METHOD:REPLY", "BEGIN:VEVENT", original("UID"),
		"DTSTAMP:" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())]
	# Local times would need the whole time zone definition, so answer in UTC
	for name, stamp in (("DTSTART", inv.start), ("DTEND", inv.end)):
		if name in inv.first:
			lines.append(original(name) if inv.allDay or inv.zone else name + ":" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(stamp)))
	lines += [original(n) for n in ("SEQUENCE", "RECURRENCE-ID", "SUMMARY", "ORGANIZER") if n in inv.first]
	name = re.sub(r'["\r\n]', "", account.get("name", ""))
	lines += ["ATTENDEE;PARTSTAT=%s%s:mailto:%s" % (answer, ';CN="%s"' % name if name else "", account["email"]),
		"END:VEVENT", "END:VCALENDAR", ""]
	subject = "%s: %s" % (ANSWERS[answer], inv.summary)
	msg = mime.build(account, [inv.organizer], [], [], subject, note or subject)
	msg.add_alternative("\r\n".join(_fold(x) for x in lines).encode("utf-8"), maintype="text", subtype="calendar",
		params={"method": "REPLY", "charset": "utf-8"})
	return msg
