# MailAssist - key list
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

from .lang import L


def helpText():
	return L("""กด NVDA+Windows+M แล้วตามด้วย:
I: กล่องจดหมาย
U: สรุปเมลที่ยังไม่อ่านทุกบัญชี
1 ถึง 9: อ่านเมลล่าสุดลำดับนั้นทันที
N: เขียนเมลใหม่
F: ค้นหา
S: รับเมลใหม่ตอนนี้
A: สลับบัญชี
Shift+A: จัดการบัญชี
D: ร่างในเครื่องนี้
O: กล่องขาออก
Z: ยกเลิกการส่งล่าสุด
C: รับเมลแล้วคัดลอกรหัส OTP ล่าสุด
H: หน้านี้
Escape: ยกเลิก

ในรายการเมล:
Enter: เปิด
เว้นวรรค: ฟังเนื้อหาโดยไม่เปิดและไม่ทำเครื่องหมายว่าอ่านแล้ว
Delete: ย้ายไปถังขยะ
Ctrl+R: ตอบกลับ
Ctrl+Shift+R: ตอบทั้งหมด
Ctrl+F: ส่งต่อ
Ctrl+U: สลับอ่านแล้วกับยังไม่อ่าน
Ctrl+G: ติดดาวหรือเอาดาวออก
Ctrl+Shift+A: เก็บถาวร
Ctrl+Shift+V: ย้ายไปโฟลเดอร์
Ctrl+Shift+J: ย้ายไปสแปม
Ctrl+Shift+L: ป้ายกำกับ Gmail หรือหมวดหมู่ Outlook
Ctrl+Shift+P: เพิ่มผู้ส่งเป็นคนสำคัญหรือเอาออก
Ctrl+Shift+U: เลิกรับข่าวสาร
ปุ่มเมนูบริบท: คำสั่งทั้งหมด รวมถึงสร้างกฎจากผู้ส่ง และตอบกลับอัตโนมัติ
Ctrl+N: เขียนใหม่
Ctrl+E: ค้นหา
Backspace: ออกจากผลการค้นหา
Shift+ลูกศร, Ctrl+เว้นวรรค, Ctrl+A: เลือกหลายฉบับ แล้วใช้คำสั่งย้าย ลบ ติดดาว หรืออ่านแล้วพร้อมกัน
Ctrl+Z: เลิกทำการย้าย ลบ ติดดาว หรืออ่านแล้ว
F5: รีเฟรช
Ctrl+F5: โหลดเมลเก่าเพิ่ม
Ctrl+1, Ctrl+2, Ctrl+3: ไปที่บัญชี โฟลเดอร์ รายการเมล
Escape: ปิด

ในหน้าต่างอ่าน:
Ctrl+Page Down, Ctrl+Page Up: ฉบับถัดไป ฉบับก่อนหน้า
Ctrl+Q: แสดงหรือซ่อนข้อความเดิม
Ctrl+T: ไฟล์แนบ
Ctrl+L: ลิงก์
Ctrl+H: มุมมอง HTML
Ctrl+I: ตอบคำเชิญประชุม
Ctrl+D: ลบ
Ctrl+Shift+L, Ctrl+Shift+P, Ctrl+Shift+U: ป้ายกำกับ คนสำคัญ เลิกรับข่าวสาร
Ctrl+R, Ctrl+Shift+R, Ctrl+F: ตอบ ตอบทั้งหมด ส่งต่อ

ในหน้าต่างเขียน:
Ctrl+Enter: ส่ง
Ctrl+K: เลือกผู้ติดต่อ
Ctrl+Shift+A: แนบไฟล์
Ctrl+T: แม่แบบข้อความ
Ctrl+S: บันทึกร่าง
Escape: บันทึกร่างและปิด""", """Press NVDA+Windows+M, then:
I: inbox
U: summary of unread mail in every account
1 to 9: read that latest message at once
N: new message
F: search
S: check for mail now
A: next account
Shift+A: manage accounts
D: drafts on this computer
O: outbox
Z: undo the latest send
C: check for mail and copy the latest one-time code
H: this list
Escape: cancel

In the message list:
Enter: open
Space: hear the text without opening it or marking it as read
Delete: move to Trash
Ctrl+R: reply
Ctrl+Shift+R: reply all
Ctrl+F: forward
Ctrl+U: read or unread
Ctrl+G: add or remove a star
Ctrl+Shift+A: archive
Ctrl+Shift+V: move to a folder
Ctrl+Shift+J: move to Spam
Ctrl+Shift+L: Gmail labels or Outlook categories
Ctrl+Shift+P: add or remove the sender as an important person
Ctrl+Shift+U: unsubscribe
Applications key: every command, including rules for a sender and automatic replies
Ctrl+N: new message
Ctrl+E: search
Backspace: leave the search results
Shift+arrows, Ctrl+Space, Ctrl+A: select several messages, then move, delete, star or mark them together
Ctrl+Z: undo a move, delete, star or read mark
F5: refresh
Ctrl+F5: load older messages
Ctrl+1, Ctrl+2, Ctrl+3: account, folder, message list
Escape: close

In the reading window:
Ctrl+Page Down, Ctrl+Page Up: next or previous message
Ctrl+Q: show or hide earlier messages
Ctrl+T: attachments
Ctrl+L: links
Ctrl+H: HTML view
Ctrl+I: answer a meeting invitation
Ctrl+D: delete
Ctrl+Shift+L, Ctrl+Shift+P, Ctrl+Shift+U: labels, important person, unsubscribe
Ctrl+R, Ctrl+Shift+R, Ctrl+F: reply, reply all, forward

In the writing window:
Ctrl+Enter: send
Ctrl+K: choose a contact
Ctrl+Shift+A: attach files
Ctrl+T: message templates
Ctrl+S: save the draft
Escape: save the draft and close""")
