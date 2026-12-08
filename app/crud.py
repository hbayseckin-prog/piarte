from sqlalchemy.orm import Session
from sqlalchemy import select, func, delete, or_, and_
from datetime import date, datetime
from . import models, schemas


# Users
def create_user(db: Session, data: schemas.UserCreate):
	from passlib.hash import pbkdf2_sha256
	password_hash = pbkdf2_sha256.hash(data.password)
	user = models.User(username=data.username, password_hash=password_hash, full_name=data.full_name, role=getattr(data, 'role', None), teacher_id=getattr(data, 'teacher_id', None))
	db.add(user)
	db.commit()
	db.refresh(user)
	return user


def get_user_by_username(db: Session, username: str):
	stmt = select(models.User).where(models.User.username == username)
	return db.scalars(stmt).first()


def list_users(db: Session):
	return db.scalars(select(models.User).order_by(models.User.created_at.desc())).all()


def update_user_password(db: Session, user_id: int, new_password: str):
	from passlib.hash import pbkdf2_sha256
	user = db.get(models.User, user_id)
	if not user:
		return None
	user.password_hash = pbkdf2_sha256.hash(new_password)
	db.commit()
	db.refresh(user)
	return user


def purge_user_account(db: Session, user: models.User) -> None:
	"""Kullanıcıyı ve bağlı kayıtlarını kalıcı siler. Commit etmez.

	Kayıt silindikten sonra kullanıcı adı boşalır; giriş ve açık oturumlar
	bu satırın yokluğuna bakarak reddedilir.
	"""
	if not user or (user.username or "").strip().lower() == "admin":
		return
	db.execute(delete(models.PushSubscription).where(models.PushSubscription.user_id == user.id))
	db.delete(user)

# Students
def create_student(db: Session, data: schemas.StudentCreate) -> models.Student:
	student = models.Student(**data.model_dump())
	db.add(student)
	db.commit()
	db.refresh(student)
	return student


def list_students(db: Session, active_only: bool = False):
	stmt = select(models.Student)
	if active_only:
		stmt = stmt.where(models.Student.is_active == True)
	return db.scalars(stmt.order_by(models.Student.created_at.desc())).all()


def find_student_by_name(db: Session, first_name: str, last_name: str):
	stmt = select(models.Student).where(
		func.lower(models.Student.first_name) == func.lower(first_name),
		func.lower(models.Student.last_name) == func.lower(last_name),
	)
	return db.scalars(stmt).first()


def get_student(db: Session, student_id: int):
	return db.get(models.Student, student_id)


def update_student(db: Session, student_id: int, data: schemas.StudentUpdate):
	student = db.get(models.Student, student_id)
	if not student:
		return None
	for k, v in data.model_dump(exclude_unset=True).items():
		setattr(student, k, v)
	db.commit()
	db.refresh(student)
	return student


def delete_student(db: Session, student_id: int) -> bool:
	"""Öğrenciyi ve ilişkili kayıtları (cascade) kalıcı olarak siler."""
	student = db.get(models.Student, student_id)
	if not student:
		return False
	db.delete(student)
	db.commit()
	return True


# Teachers
def create_teacher(db: Session, data: schemas.TeacherCreate):
	teacher = models.Teacher(**data.model_dump())
	db.add(teacher)
	db.commit()
	db.refresh(teacher)
	return teacher


def update_teacher(db: Session, teacher_id: int, data: schemas.TeacherUpdate):
	teacher = db.get(models.Teacher, teacher_id)
	if not teacher:
		return None
	for k, v in data.model_dump(exclude_unset=True).items():
		setattr(teacher, k, v)
	db.commit()
	db.refresh(teacher)
	return teacher


def list_teachers(db: Session, active_only: bool = True):
	stmt = select(models.Teacher).order_by(models.Teacher.created_at.desc())
	if active_only:
		stmt = stmt.where(models.Teacher.is_active == True)
	return db.scalars(stmt).all()


def delete_teacher(db: Session, teacher_id: int):
	"""Öğretmeni pasifleştirir; yoklama kayıtları korunur, öğrenci atamaları kaldırılır."""
	teacher = db.get(models.Teacher, teacher_id)
	if not teacher or not getattr(teacher, "is_active", True):
		return None

	# Öğrenci–öğretmen atamalarını kaldır (yeni öğretmene atanabilsinler)
	for link in db.scalars(
		select(models.TeacherStudent).where(models.TeacherStudent.teacher_id == teacher_id)
	).all():
		db.delete(link)

	# Öğretmen giriş hesaplarını sil (bildirim aboneliği varsa da)
	for user in db.scalars(select(models.User).where(models.User.teacher_id == teacher_id)).all():
		purge_user_account(db, user)

	# Yoklaması olmayan ders programı slotlarını temizle; yoklamalı dersler kalır
	for lesson in list_lessons_by_teacher(db, teacher_id):
		attendance_count = db.scalar(
			select(func.count(models.Attendance.id)).where(models.Attendance.lesson_id == lesson.id)
		) or 0
		if int(attendance_count) == 0:
			db.delete(lesson)

	teacher.is_active = False
	db.commit()
	db.refresh(teacher)
	return teacher


def get_teacher(db: Session, teacher_id: int):
	return db.get(models.Teacher, teacher_id)


def find_teacher_by_name(db: Session, first_name: str, last_name: str):
	stmt = select(models.Teacher).where(
		func.lower(models.Teacher.first_name) == func.lower(first_name),
		func.lower(models.Teacher.last_name) == func.lower(last_name),
	)
	return db.scalars(stmt).first()


def get_or_create_teacher(db: Session, first_name: str, last_name: str):
	teacher = find_teacher_by_name(db, first_name, last_name)
	if teacher:
		return teacher, False
	payload = schemas.TeacherCreate(first_name=first_name, last_name=last_name)
	teacher = create_teacher(db, payload)
	return teacher, True


def assign_student_to_teacher(db: Session, teacher_id: int, student_id: int, commit: bool = False):
	link = db.scalars(select(models.TeacherStudent).where(models.TeacherStudent.student_id == student_id)).first()
	if link:
		if link.teacher_id != teacher_id:
			link.teacher_id = teacher_id
			if commit:
				db.commit()
				db.refresh(link)
		return link
	link = models.TeacherStudent(teacher_id=teacher_id, student_id=student_id)
	db.add(link)
	if commit:
		db.commit()
		db.refresh(link)
	return link


def list_students_by_teacher(db: Session, teacher_id: int, active_only: bool = True):
	# Öğretmene atanmış öğrencileri getir
	try:
		stmt = (
			select(models.Student)
			.join(models.TeacherStudent, models.TeacherStudent.student_id == models.Student.id)
			.where(models.TeacherStudent.teacher_id == teacher_id)
		)
		if active_only:
			stmt = stmt.where(models.Student.is_active == True)
		stmt = stmt.order_by(models.Student.first_name.asc(), models.Student.last_name.asc())
		students = db.scalars(stmt).all()
		return list(students) if students else []
	except Exception:
		# Hata durumunda boş liste döndür
		return []


def reset_teacher_student_links(db: Session):
	db.execute(delete(models.TeacherStudent))
	db.commit()


def delete_attendance(db: Session, attendance_id: int):
	"""Tek bir yoklama kaydını sil (yalnızca ilgili attendance satırı)."""
	import logging
	import sys
	
	# Logları hem console'a hem de dosyaya yaz
	logging.basicConfig(
		level=logging.INFO,
		format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
		handlers=[
			logging.StreamHandler(sys.stdout),
			logging.FileHandler('attendance_deletion.log', encoding='utf-8')
		]
	)
	
	attendance = db.get(models.Attendance, attendance_id)
	if not attendance:
		logging.warning(f"❌ Yoklama kaydı bulunamadı: ID={attendance_id}")
		return None
	
	lesson_id = attendance.lesson_id
	student_id = attendance.student_id
	
	logging.info(f"🔍 Yoklama silme işlemi başlatıldı: ID={attendance_id}, Öğrenci={student_id}, Ders={lesson_id}")
	
	# SİLME ÖNCESİ DURUM KONTROLÜ
	lesson_student_before = db.scalars(
		select(models.LessonStudent)
		.where(models.LessonStudent.lesson_id == lesson_id, models.LessonStudent.student_id == student_id)
	).first()
	
	attendances_before = db.scalars(
		select(models.Attendance)
		.where(models.Attendance.lesson_id == lesson_id, models.Attendance.student_id == student_id)
	).all()
	
	logging.info(f"📊 SİLME ÖNCESİ DURUM:")
	logging.info(f"   - LessonStudent ilişkisi var mı: {lesson_student_before is not None}")
	logging.info(f"   - Toplam yoklama kaydı sayısı: {len(attendances_before)}")
	
	# Yoklama kaydını sil
	db.delete(attendance)
	logging.info(f"✅ Yoklama kaydı silindi: ID={attendance_id}")
	
	# KRİTİK: Yoklama silerken LessonStudent ilişkisine dokunma.
	# Aksi halde geçmiş/gelecek yoklama akışları beklenmedik şekilde etkilenebilir.
	lesson_student = db.scalars(
		select(models.LessonStudent)
		.where(models.LessonStudent.lesson_id == lesson_id, models.LessonStudent.student_id == student_id)
	).first()
	logging.info(
		f"ℹ️ LessonStudent ilişkisi korunuyor: Ders={lesson_id}, Öğrenci={student_id}, Var mı={lesson_student is not None}"
	)
	
	# Commit öncesi flush yap
	db.flush()
	logging.info(f"🔄 Flush yapıldı")
	
	# Commit yap
	db.commit()
	logging.info(f"💾 Commit yapıldı")
	
	# SİLME SONRASI DURUM KONTROLÜ (yeni session ile)
	from .db import SessionLocal
	check_db = SessionLocal()
	try:
		lesson_student_after = check_db.scalars(
			select(models.LessonStudent)
			.where(models.LessonStudent.lesson_id == lesson_id, models.LessonStudent.student_id == student_id)
		).first()
		
		attendances_after = check_db.scalars(
			select(models.Attendance)
			.where(models.Attendance.lesson_id == lesson_id, models.Attendance.student_id == student_id)
		).all()
		
		logging.info(f"📊 SİLME SONRASI DURUM:")
		logging.info(f"   - LessonStudent ilişkisi var mı: {lesson_student_after is not None}")
		logging.info(f"   - Toplam yoklama kaydı sayısı: {len(attendances_after)}")
		
		if lesson_student_after:
			logging.info(f"✅ BAŞARILI: LessonStudent ilişkisi korundu. ID={lesson_student_after.id}")
		else:
			logging.warning(f"⚠️ UYARI: LessonStudent ilişkisi bulunmuyor")
			
		if len(attendances_after) > 0:
			logging.warning(f"⚠️ UYARI: Hala {len(attendances_after)} yoklama kaydı var")
		else:
			logging.info(f"✅ BAŞARILI: Tüm yoklama kayıtları silindi")
	finally:
		check_db.close()
	
	logging.info(f"✅ Yoklama silme işlemi tamamlandı: ID={attendance_id}")
	return attendance


def delete_all_attendances(db: Session):
	"""Tüm yoklama kayıtlarını sil"""
	from sqlalchemy import delete
	import logging
	logging.warning("Tüm yoklama kayıtları siliniyor...")
	result = db.execute(delete(models.Attendance))
	count = result.rowcount
	db.commit()
	logging.warning(f"{count} yoklama kaydı silindi")
	return count


# Courses
def create_course(db: Session, name: str):
	course = models.Course(name=name)
	db.add(course)
	db.commit()
	db.refresh(course)
	return course


def create_course_from_schema(db: Session, data: schemas.CourseCreate):
	course = models.Course(**data.model_dump())
	db.add(course)
	db.commit()
	db.refresh(course)
	return course


def get_course(db: Session, course_id: int):
	return db.get(models.Course, course_id)


def get_course_by_name(db: Session, name: str):
	stmt = select(models.Course).where(models.Course.name == name)
	return db.scalars(stmt).first()


def update_course(db: Session, course_id: int, data: schemas.CourseUpdate):
	course = db.get(models.Course, course_id)
	if not course:
		return None
	for k, v in data.model_dump(exclude_unset=True).items():
		setattr(course, k, v)
	db.commit()
	db.refresh(course)
	return course


def delete_course(db: Session, course_id: int):
	course = db.get(models.Course, course_id)
	if not course:
		return False
	db.delete(course)
	db.commit()
	return True


def list_courses(db: Session):
	return db.scalars(select(models.Course).order_by(models.Course.name)).all()


# Enrollment
def enroll_student(db: Session, student_id: int, course_id: int, commit: bool = True):
	# Önce kontrol et, zaten kayıtlı mı?
	existing = db.scalars(
		select(models.Enrollment)
		.where(models.Enrollment.student_id == student_id, models.Enrollment.course_id == course_id)
	).first()
	if existing:
		return existing
	enrollment = models.Enrollment(student_id=student_id, course_id=course_id)
	db.add(enrollment)
	if commit:
		db.commit()
		db.refresh(enrollment)
	return enrollment


# Lesson Students
def _enforce_single_student_slot_per_teacher_day(
	db: Session,
	teacher_id: int,
	student_id: int,
	target_lesson_id: int,
	target_weekday: int,
):
	"""
	Aynı öğretmen + aynı gün için öğrenciyi tek ders slotunda tutar.
	Hedef ders dışındaki LessonStudent kayıtlarını temizler.
	"""
	conflicting_links = db.scalars(
		select(models.LessonStudent)
		.join(models.Lesson, models.Lesson.id == models.LessonStudent.lesson_id)
		.where(
			models.LessonStudent.student_id == student_id,
			models.Lesson.teacher_id == teacher_id,
			models.Lesson.id != target_lesson_id,
		)
	).all()
	for link in conflicting_links:
		other_lesson = db.get(models.Lesson, link.lesson_id)
		if not other_lesson or not other_lesson.lesson_date:
			continue
		if other_lesson.lesson_date.weekday() == target_weekday:
			db.delete(link)


def assign_student_to_lesson(db: Session, lesson_id: int, student_id: int):
	lesson = db.get(models.Lesson, lesson_id)
	if lesson and lesson.lesson_date and lesson.teacher_id:
		_enforce_single_student_slot_per_teacher_day(
			db=db,
			teacher_id=lesson.teacher_id,
			student_id=student_id,
			target_lesson_id=lesson_id,
			target_weekday=lesson.lesson_date.weekday(),
		)
	# Öğrenci zaten bu derse atanmış mı kontrol et
	existing = db.scalars(
		select(models.LessonStudent)
		.where(models.LessonStudent.lesson_id == lesson_id, models.LessonStudent.student_id == student_id)
	).first()
	if existing:
		return existing
	link = models.LessonStudent(lesson_id=lesson_id, student_id=student_id)
	db.add(link)
	# commit yapma, çağıran fonksiyon commit yapacak
	return link


def remove_student_from_lesson(db: Session, lesson_id: int, student_id: int) -> bool:
	"""
	Öğrenciyi ders slotundan çıkarır (LessonStudent silinir).
	Geçmiş yoklama (Attendance), kurs kaydı ve öğretmen bağlantısına dokunulmaz.
	"""
	link = db.scalars(
		select(models.LessonStudent)
		.where(models.LessonStudent.lesson_id == lesson_id, models.LessonStudent.student_id == student_id)
	).first()
	if not link:
		return False
	db.delete(link)
	# commit yapma, çağıran fonksiyon commit yapacak
	return True


def list_students_by_lesson(db: Session, lesson_id: int, active_only: bool = True):
	stmt = (
		select(models.Student)
		.join(models.LessonStudent, models.LessonStudent.student_id == models.Student.id)
		.where(models.LessonStudent.lesson_id == lesson_id)
	)
	if active_only:
		stmt = stmt.where(models.Student.is_active == True)
	stmt = stmt.order_by(models.Student.first_name.asc(), models.Student.last_name.asc())
	return db.scalars(stmt).all()


# Lessons
def create_lesson(db: Session, data: schemas.LessonCreate):
	lesson = models.Lesson(**data.model_dump())
	db.add(lesson)
	db.commit()
	db.refresh(lesson)
	return lesson


def get_lesson(db: Session, lesson_id: int):
	return db.get(models.Lesson, lesson_id)


def update_lesson(db: Session, lesson_id: int, data: schemas.LessonUpdate):
	lesson = db.get(models.Lesson, lesson_id)
	if not lesson:
		return None
	for k, v in data.model_dump(exclude_unset=True).items():
		setattr(lesson, k, v)

	# Ders günü/öğretmeni değiştiyse, derse bağlı öğrenciler için aynı gün tek slot kuralını uygula.
	if lesson.teacher_id and lesson.lesson_date:
		linked_students = db.scalars(
			select(models.LessonStudent).where(models.LessonStudent.lesson_id == lesson.id)
		).all()
		for ls in linked_students:
			_enforce_single_student_slot_per_teacher_day(
				db=db,
				teacher_id=lesson.teacher_id,
				student_id=ls.student_id,
				target_lesson_id=lesson.id,
				target_weekday=lesson.lesson_date.weekday(),
			)
	db.commit()
	db.refresh(lesson)
	return lesson


def delete_lesson(db: Session, lesson_id: int):
	"""Dersi siler. Bu derse ait yoklama kaydı varsa silmez (yoklamaların kendiliğinden silinmesini önler)."""
	lesson = db.get(models.Lesson, lesson_id)
	if not lesson:
		return None
	# Yoklama kaydı varsa dersi silme — CASCADE ile yoklamaların silinmesini engelle
	attendance_count = db.scalars(
		select(func.count(models.Attendance.id)).where(models.Attendance.lesson_id == lesson_id)
	).first() or 0
	if attendance_count and int(attendance_count) > 0:
		return False
	db.delete(lesson)
	db.commit()
	return True


def list_lessons_by_teacher(db: Session, teacher_id: int):
	stmt = select(models.Lesson).where(models.Lesson.teacher_id == teacher_id).order_by(models.Lesson.lesson_date.asc(), models.Lesson.start_time.asc())
	return db.scalars(stmt).all()


def list_lessons_by_student(db: Session, student_id: int):
	"""Öğrencinin atandığı dersleri getirir (LessonStudent tablosu üzerinden)"""
	stmt = (
		select(models.Lesson)
		.join(models.LessonStudent, models.LessonStudent.lesson_id == models.Lesson.id)
		.where(models.LessonStudent.student_id == student_id)
		.order_by(models.Lesson.lesson_date.asc(), models.Lesson.start_time.asc())
	)
	return db.scalars(stmt).all()


def _lessons_with_students_from_lesson_rows(db: Session, lessons: list) -> list[dict]:
	if not lessons:
		return []

	lesson_ids = [lesson.id for lesson in lessons]
	lesson_student_rows = db.scalars(
		select(models.LessonStudent).where(models.LessonStudent.lesson_id.in_(lesson_ids))
	).all()
	student_ids = {row.student_id for row in lesson_student_rows}
	students_map = {
		s.id: s for s in db.scalars(
			select(models.Student).where(models.Student.id.in_(student_ids))
			.order_by(models.Student.first_name.asc(), models.Student.last_name.asc())
		).all()
	} if student_ids else {}
	students_by_lesson: dict[int, list] = {lesson_id: [] for lesson_id in lesson_ids}
	for row in lesson_student_rows:
		student = students_map.get(row.student_id)
		if student:
			students_by_lesson[row.lesson_id].append(student)

	# Program yalnızca LessonStudent atamalarını gösterir.
	# Eski yoklama fallback'i kaldırıldı: aksi halde dersten çıkarılan öğrenci
	# programda görünmeye devam eder, listede ise tek kayıt çıkar.
	out = []
	for lesson in lessons:
		out.append({"lesson": lesson, "students": students_by_lesson.get(lesson.id, [])})
	return out


def lessons_with_students_by_teacher(db: Session, teacher_id: int):
	from sqlalchemy.orm import joinedload
	lessons = db.query(models.Lesson).options(
		joinedload(models.Lesson.course),
		joinedload(models.Lesson.teacher)
	).filter(models.Lesson.teacher_id == teacher_id).order_by(
		models.Lesson.lesson_date.asc(),
		models.Lesson.start_time.asc()
	).all()
	return _lessons_with_students_from_lesson_rows(db, lessons)


def lessons_with_students_by_teacher_ids(db: Session, teacher_ids: list[int]) -> dict[int, list[dict]]:
	from sqlalchemy.orm import joinedload
	if not teacher_ids:
		return {}

	lessons = db.query(models.Lesson).options(
		joinedload(models.Lesson.course),
		joinedload(models.Lesson.teacher)
	).filter(models.Lesson.teacher_id.in_(teacher_ids)).order_by(
		models.Lesson.teacher_id.asc(),
		models.Lesson.lesson_date.asc(),
		models.Lesson.start_time.asc(),
	).all()

	lessons_by_teacher: dict[int, list] = {teacher_id: [] for teacher_id in teacher_ids}
	for lesson in lessons:
		lessons_by_teacher.setdefault(lesson.teacher_id, []).append(lesson)

	return {
		teacher_id: _lessons_with_students_from_lesson_rows(db, teacher_lessons)
		for teacher_id, teacher_lessons in lessons_by_teacher.items()
		if teacher_lessons
	}


# Attendance
def find_attendance_duplicate_student_ids(
	db: Session,
	*,
	lesson_id: int,
	student_ids: list[int],
	attendance_date,
) -> set[int]:
	if not student_ids:
		return set()
	from sqlalchemy import func
	rows = db.scalars(
		select(models.Attendance.student_id)
		.where(
			models.Attendance.lesson_id == lesson_id,
			models.Attendance.student_id.in_(student_ids),
			func.date(models.Attendance.marked_at) == attendance_date,
		)
	).all()
	return set(rows)


def create_attendances_bulk(db: Session, items: list[schemas.AttendanceCreate]) -> int:
	if not items:
		return 0
	from datetime import datetime
	for item in items:
		db.add(
			models.Attendance(
				lesson_id=item.lesson_id,
				student_id=item.student_id,
				status=str(item.status).strip().upper(),
				marked_at=item.marked_at or datetime.utcnow(),
				note=item.note if hasattr(item, "note") and item.note else None,
			)
		)
	db.commit()
	return len(items)


def mark_attendance(db: Session, data: schemas.AttendanceCreate, commit: bool = True):
	# Her yoklama ayrı bir kayıt olarak oluşturulur - mevcut kayıt kontrolü yok
	import logging
	from datetime import datetime
	
	attendance = models.Attendance(
		lesson_id=data.lesson_id,
		student_id=data.student_id,
		status=str(data.status).strip().upper(),
		marked_at=data.marked_at if hasattr(data, 'marked_at') and data.marked_at else datetime.utcnow(),
		note=data.note if hasattr(data, 'note') and data.note else None
	)
	db.add(attendance)
	
	if commit:
		db.commit()
		db.refresh(attendance)
		logging.info(f"Yeni yoklama kaydı oluşturuldu: Öğrenci {data.student_id}, Ders {data.lesson_id}, Durum: {attendance.status}")
	else:
		db.flush()
		logging.info(f"Yoklama session'a yazıldı (commit=False): Öğrenci {data.student_id}, Durum: {attendance.status}")
	
	return attendance


def list_attendance_for_lesson(db: Session, lesson_id: int):
	stmt = select(models.Attendance).where(models.Attendance.lesson_id == lesson_id)
	return db.scalars(stmt).all()


def update_attendance(db: Session, attendance_id: int, status: str | None = None, marked_at: datetime | None = None, note: str | None = None):
	"""Yoklama kaydını güncelle"""
	attendance = db.get(models.Attendance, attendance_id)
	if not attendance:
		return None
	
	if status is not None:
		attendance.status = str(status).strip().upper()
	if marked_at is not None:
		attendance.marked_at = marked_at
	if note is not None:
		attendance.note = note
	
	db.commit()
	db.refresh(attendance)
	return attendance


def fold_student_name(value: str) -> str:
	"""Türkçe İ/I farkını koruyarak ada göre karşılaştırmak için küçültür."""
	text = (value or "").strip().replace("İ", "i").replace("I", "ı")
	return text.lower()


def student_name_matches_prefix(full_name: str, term: str) -> bool:
	"""Öğrenci adı filtresi: yazılan metnin ilk 3 harfi ad, soyad veya tam adla eşleşmeli."""
	term = fold_student_name(term)
	if len(term) < 3:
		return False
	prefix = term[:3]
	normalized = fold_student_name(full_name)
	parts = normalized.split()
	first = parts[0] if parts else ""
	last = parts[-1] if len(parts) > 1 else ""
	return first.startswith(prefix) or last.startswith(prefix) or normalized.startswith(prefix)


def attendance_status_filter(status: str):
	"""Yoklama durumu filtresi (TELAFI/LATE ve ABSENT/UNEXCUSED_ABSENT uyumluluğu)."""
	normalized = (status or "").strip().upper()
	if normalized == "TELAFI":
		return models.Attendance.status.in_(["TELAFI", "LATE"])
	if normalized == "UNEXCUSED_ABSENT":
		return models.Attendance.status.in_(["UNEXCUSED_ABSENT", "ABSENT"])
	return models.Attendance.status == normalized


def _marked_day(marked_at):
	if marked_at is None:
		return None
	if isinstance(marked_at, datetime):
		return marked_at.date()
	if isinstance(marked_at, date):
		return marked_at
	return None


def pair_pending_telafi(
	pending: list[tuple[int, datetime | None]],
	telafi: list[tuple[int, datetime | None]],
) -> dict[int, datetime | None]:
	"""Aynı öğrenci ve kurstaki telafi yoklamasını bekleyen kayda bağlar.

	En eski telafisi alınacak kayıt, aynı gün veya sonraki en eski telafi ile kapanır.
	Her yoklama yalnızca bir kez eşleşir.
	"""
	pending_sorted = sorted(pending, key=lambda item: (_marked_day(item[1]) or date.min, item[0]))
	telafi_sorted = sorted(telafi, key=lambda item: (_marked_day(item[1]) or date.min, item[0]))
	used: set[int] = set()
	result: dict[int, datetime | None] = {}
	for _telafi_id, telafi_at in telafi_sorted:
		telafi_day = _marked_day(telafi_at)
		match_id = None
		for pending_id, pending_at in pending_sorted:
			if pending_id in used:
				continue
			pending_day = _marked_day(pending_at)
			if telafi_day is not None and pending_day is not None and pending_day > telafi_day:
				break
			match_id = pending_id
			break
		if match_id is None:
			continue
		used.add(match_id)
		result[match_id] = telafi_at
	return result


def completed_telafi_dates(db: Session, student_ids) -> dict[int, datetime | None]:
	"""TELAFI_ALINACAK yoklama id -> bu kaydı kapatan telafi yoklamasının marked_at değeri."""
	ids = [sid for sid in {sid for sid in student_ids if sid}]
	if not ids:
		return {}
	rows = db.execute(
		select(models.Attendance, models.Lesson.course_id)
		.outerjoin(models.Lesson, models.Attendance.lesson_id == models.Lesson.id)
		.where(models.Attendance.student_id.in_(ids))
		.where(models.Attendance.status.in_(["TELAFI_ALINACAK", "TELAFI", "LATE"]))
	).all()
	groups: dict[tuple[int, int | None], dict[str, list]] = {}
	for att, course_id in rows:
		bucket = groups.setdefault((att.student_id, course_id), {"pending": [], "done": []})
		status = (att.status or "").upper()
		if status == "TELAFI_ALINACAK":
			bucket["pending"].append((att.id, att.marked_at))
		elif status in ("TELAFI", "LATE"):
			bucket["done"].append((att.id, att.marked_at))
	completed: dict[int, datetime | None] = {}
	for bucket in groups.values():
		completed.update(pair_pending_telafi(bucket["pending"], bucket["done"]))
	return completed


def annotate_completed_telafi(db: Session, entries: list[dict]) -> list[dict]:
	"""Yoklama satırlarına, telafisi alınmışsa tarih bilgisini ekler."""
	student_ids = []
	for entry in entries:
		att = entry.get("attendance")
		entry["telafi_completed"] = False
		entry["telafi_done_at"] = None
		if att and (att.status or "").upper() == "TELAFI_ALINACAK":
			student_ids.append(att.student_id)
	if not student_ids:
		return entries
	completed = completed_telafi_dates(db, student_ids)
	for entry in entries:
		att = entry.get("attendance")
		if not att or att.id not in completed:
			continue
		entry["telafi_completed"] = True
		entry["telafi_done_at"] = completed[att.id]
	return entries


def list_open_telafi_alinacak_entries(
	db: Session,
	*,
	teacher_id: int | None = None,
	start_date: date | None = None,
	end_date: date | None = None,
) -> list[dict]:
	"""Telafisi henüz kapanmamış Telafisi Alınacak yoklamaları döndürür."""
	stmt = (
		select(models.Attendance)
		.outerjoin(models.Lesson, models.Attendance.lesson_id == models.Lesson.id)
		.where(models.Attendance.status == "TELAFI_ALINACAK")
	)
	if teacher_id:
		stmt = stmt.where(models.Lesson.teacher_id == teacher_id)
	if start_date:
		stmt = stmt.where(models.Attendance.marked_at >= datetime.combine(start_date, datetime.min.time()))
	if end_date:
		stmt = stmt.where(models.Attendance.marked_at <= datetime.combine(end_date, datetime.max.time()))
	stmt = stmt.order_by(models.Attendance.marked_at.desc(), models.Attendance.id.desc())
	attendances = db.scalars(stmt).all()
	if not attendances:
		return []

	lesson_ids = {att.lesson_id for att in attendances if att.lesson_id}
	student_ids = {att.student_id for att in attendances if att.student_id}
	lessons_map = {
		lesson.id: lesson
		for lesson in db.scalars(select(models.Lesson).where(models.Lesson.id.in_(lesson_ids))).all()
	} if lesson_ids else {}
	students_map = {
		student.id: student
		for student in db.scalars(select(models.Student).where(models.Student.id.in_(student_ids))).all()
	} if student_ids else {}
	teacher_ids = {lesson.teacher_id for lesson in lessons_map.values() if lesson.teacher_id}
	course_ids = {lesson.course_id for lesson in lessons_map.values() if lesson.course_id}
	teachers_map = {
		teacher.id: teacher
		for teacher in db.scalars(select(models.Teacher).where(models.Teacher.id.in_(teacher_ids))).all()
	} if teacher_ids else {}
	courses_map = {
		course.id: course
		for course in db.scalars(select(models.Course).where(models.Course.id.in_(course_ids))).all()
	} if course_ids else {}

	entries: list[dict] = []
	for att in attendances:
		lesson = lessons_map.get(att.lesson_id)
		entries.append({
			"attendance": att,
			"lesson": lesson,
			"student": students_map.get(att.student_id),
			"teacher": teachers_map.get(lesson.teacher_id) if lesson and lesson.teacher_id else None,
			"course": courses_map.get(lesson.course_id) if lesson and lesson.course_id else None,
		})
	annotate_completed_telafi(db, entries)
	return [entry for entry in entries if not entry.get("telafi_completed")]


def annotate_report_completed_telafi(db: Session, report: list[dict]) -> list[dict]:
	"""Puantaj satırlarına, listedeki telafisi alınacak kayıtların kapanış tarihlerini ekler."""
	student_ids = []
	for item in report:
		for student_data in item.get("students") or []:
			student_data["telafi_completed"] = False
			student_data["telafi_done_labels"] = []
			if student_data.get("pending_attendance_ids"):
				student_ids.append(student_data["student"].id)
	if not student_ids:
		return report
	completed = completed_telafi_dates(db, student_ids)
	for item in report:
		for student_data in item.get("students") or []:
			labels = []
			matched = False
			for pending_id in student_data.get("pending_attendance_ids") or []:
				if pending_id not in completed:
					continue
				matched = True
				done_at = completed[pending_id]
				day = _marked_day(done_at)
				if day is not None:
					labels.append(day.strftime("%d.%m.%Y"))
			student_data["telafi_completed"] = matched
			student_data["telafi_done_labels"] = labels
	return report


def list_all_attendances(db: Session, limit: int = 100, teacher_id: int | None = None, student_id: int | None = None, course_id: int | None = None, status: str | None = None, start_date: date | None = None, end_date: date | None = None, order_by: str = "marked_at_desc"):
	needs_join = teacher_id is not None or course_id is not None

	if needs_join:
		stmt = select(models.Attendance).outerjoin(models.Lesson, models.Attendance.lesson_id == models.Lesson.id)
	else:
		stmt = select(models.Attendance).outerjoin(models.Lesson, models.Attendance.lesson_id == models.Lesson.id)
	
	# Filtreleme
	if teacher_id:
		stmt = stmt.where(models.Lesson.teacher_id == teacher_id)
	if student_id:
		stmt = stmt.where(models.Attendance.student_id == student_id)
	if course_id:
		stmt = stmt.where(models.Lesson.course_id == course_id)
	if status and status.strip():
		stmt = stmt.where(attendance_status_filter(status))
	# Tarih filtreleri artık yoklama zamanına (marked_at) göre
	if start_date:
		from datetime import datetime
		start_datetime = datetime.combine(start_date, datetime.min.time())
		stmt = stmt.where(models.Attendance.marked_at >= start_datetime)
	if end_date:
		from datetime import datetime
		end_datetime = datetime.combine(end_date, datetime.max.time())
		stmt = stmt.where(models.Attendance.marked_at <= end_datetime)
	
	# Sıralama - artık sadece marked_at'e göre (lesson_date kaldırıldı)
	if order_by == "marked_at_desc" or order_by == "lesson_date_desc":
		stmt = stmt.order_by(models.Attendance.marked_at.desc())
	elif order_by == "marked_at_asc" or order_by == "lesson_date_asc":
		stmt = stmt.order_by(models.Attendance.marked_at.asc())
	else:
		stmt = stmt.order_by(models.Attendance.marked_at.desc())
	
	stmt = stmt.limit(limit)
	return db.scalars(stmt).all()


# Payments
def create_payment(db: Session, data: schemas.PaymentCreate):
	payload = data.model_dump()
	if not payload.get("payment_date"):
		payload["payment_date"] = None  # default handled by model
	payment = models.Payment(**payload)
	db.add(payment)
	db.commit()
	db.refresh(payment)
	return payment


def list_payments_by_student(db: Session, student_id: int):
	stmt = select(models.Payment).where(models.Payment.student_id == student_id).order_by(models.Payment.payment_date.desc())
	return db.scalars(stmt).all()


def get_payment(db: Session, payment_id: int):
	"""Ödeme kaydını getirir"""
	return db.get(models.Payment, payment_id)


def update_payment(db: Session, payment_id: int, data: schemas.PaymentUpdate):
	"""Ödeme kaydını günceller"""
	payment = db.get(models.Payment, payment_id)
	if not payment:
		return None
	payload = data.model_dump()
	if not payload.get("payment_date"):
		payload["payment_date"] = None
	for key, value in payload.items():
		setattr(payment, key, value)
	db.commit()
	db.refresh(payment)
	return payment


def delete_payment(db: Session, payment_id: int):
	"""Ödeme kaydını siler"""
	payment = db.get(models.Payment, payment_id)
	if payment:
		db.delete(payment)
		db.commit()
		return True
	return False


# Expenses (Finans / Giderler)
EXPENSE_CATEGORIES = ["Kira", "Fatura", "Personel", "Malzeme", "Vergi", "Diğer"]


def create_expense(db: Session, data: schemas.ExpenseCreate):
	payload = data.model_dump()
	if not payload.get("expense_date"):
		payload["expense_date"] = date.today()
	if not payload.get("category"):
		payload["category"] = "Diğer"
	expense = models.Expense(**payload)
	db.add(expense)
	db.commit()
	db.refresh(expense)
	return expense


def get_expense(db: Session, expense_id: int):
	return db.get(models.Expense, expense_id)


def list_expenses(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
	category: str | None = None,
):
	stmt = select(models.Expense)
	if start_date:
		stmt = stmt.where(models.Expense.expense_date >= start_date)
	if end_date:
		stmt = stmt.where(models.Expense.expense_date <= end_date)
	if category and category.strip():
		stmt = stmt.where(models.Expense.category == category.strip())
	stmt = stmt.order_by(models.Expense.expense_date.desc(), models.Expense.id.desc())
	return db.scalars(stmt).all()


def update_expense(db: Session, expense_id: int, data: schemas.ExpenseUpdate):
	expense = db.get(models.Expense, expense_id)
	if not expense:
		return None
	payload = data.model_dump()
	if not payload.get("expense_date"):
		payload["expense_date"] = date.today()
	for key, value in payload.items():
		setattr(expense, key, value)
	db.commit()
	db.refresh(expense)
	return expense


def delete_expense(db: Session, expense_id: int) -> bool:
	expense = db.get(models.Expense, expense_id)
	if not expense:
		return False
	db.delete(expense)
	db.commit()
	return True


def sum_expenses(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
	category: str | None = None,
) -> float:
	q = db.query(func.coalesce(func.sum(models.Expense.amount_try), 0))
	if start_date:
		q = q.filter(models.Expense.expense_date >= start_date)
	if end_date:
		q = q.filter(models.Expense.expense_date <= end_date)
	if category and category.strip():
		q = q.filter(models.Expense.category == category.strip())
	return float(q.scalar() or 0)


def sum_payments_by_method(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
) -> dict[str, float]:
	"""Nakit / EFT(IBAN) / Kart toplamları."""
	q = db.query(models.Payment.method, func.coalesce(func.sum(models.Payment.amount_try), 0))
	if start_date:
		q = q.filter(models.Payment.payment_date >= start_date)
	if end_date:
		q = q.filter(models.Payment.payment_date <= end_date)
	q = q.group_by(models.Payment.method)
	result = {"Nakit": 0.0, "EFT": 0.0, "Kart": 0.0, "Diğer": 0.0}
	for method, total in q.all():
		key = (method or "").strip()
		amount = float(total or 0)
		if key in ("Nakit", "EFT", "Kart"):
			result[key] += amount
		else:
			result["Diğer"] += amount
	return result


def sum_payments_total(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
) -> float:
	q = db.query(func.coalesce(func.sum(models.Payment.amount_try), 0))
	if start_date:
		q = q.filter(models.Payment.payment_date >= start_date)
	if end_date:
		q = q.filter(models.Payment.payment_date <= end_date)
	return float(q.scalar() or 0)


def monthly_payment_totals(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
) -> list[dict]:
	"""Aylık tahsilat toplamları (grafik için)."""
	payments = db.query(models.Payment)
	if start_date:
		payments = payments.filter(models.Payment.payment_date >= start_date)
	if end_date:
		payments = payments.filter(models.Payment.payment_date <= end_date)
	buckets: dict[str, float] = {}
	for p in payments.all():
		if not p.payment_date:
			continue
		key = p.payment_date.strftime("%Y-%m")
		buckets[key] = buckets.get(key, 0.0) + float(p.amount_try or 0)
	return [{"month": k, "total": buckets[k]} for k in sorted(buckets.keys())]


def monthly_expense_totals(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
) -> list[dict]:
	expenses = list_expenses(db, start_date=start_date, end_date=end_date)
	buckets: dict[str, float] = {}
	for e in expenses:
		if not e.expense_date:
			continue
		key = e.expense_date.strftime("%Y-%m")
		buckets[key] = buckets.get(key, 0.0) + float(e.amount_try or 0)
	return [{"month": k, "total": buckets[k]} for k in sorted(buckets.keys())]


def expense_totals_by_category(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
) -> list[dict]:
	q = db.query(models.Expense.category, func.coalesce(func.sum(models.Expense.amount_try), 0))
	if start_date:
		q = q.filter(models.Expense.expense_date >= start_date)
	if end_date:
		q = q.filter(models.Expense.expense_date <= end_date)
	q = q.group_by(models.Expense.category)
	return [{"category": (cat or "Diğer"), "total": float(total or 0)} for cat, total in q.all()]


_UNSET_TEACHER_NAME_TOKENS = {"belirtilmedi", "atanmamış", "atanmamis", "atanmamıs"}


def display_teacher_name(first_name: str | None, last_name: str | None, teacher_id: int | None = None) -> str:
	"""Öğretmen adı. Soyad yerine konan 'Belirtilmedi' listede gösterilmez."""
	first = (first_name or "").strip()
	last = (last_name or "").strip()
	if last.casefold() in _UNSET_TEACHER_NAME_TOKENS:
		last = ""
	name = f"{first} {last}".strip()
	if name:
		return name
	if teacher_id:
		return f"Öğretmen #{teacher_id}"
	return "Atanmamış"


def _direct_teacher_id_by_student(db: Session) -> dict[int, int]:
	rows = db.query(models.TeacherStudent.student_id, models.TeacherStudent.teacher_id).all()
	return {student_id: teacher_id for student_id, teacher_id in rows if teacher_id}


def _lesson_teacher_id_by_student(db: Session, student_ids: list[int] | None = None) -> dict[int, int]:
	"""Öğrencinin derslerindeki öğretmen. Birden fazla ise en çok dersi olan seçilir."""
	q = (
		db.query(
			models.LessonStudent.student_id,
			models.Lesson.teacher_id,
			func.count(models.LessonStudent.id),
		)
		.join(models.Lesson, models.Lesson.id == models.LessonStudent.lesson_id)
		.filter(models.Lesson.teacher_id.isnot(None))
	)
	if student_ids is not None:
		if not student_ids:
			return {}
		q = q.filter(models.LessonStudent.student_id.in_(student_ids))
	rows = q.group_by(models.LessonStudent.student_id, models.Lesson.teacher_id).all()
	best: dict[int, tuple[int, int]] = {}
	for student_id, teacher_id, lesson_count in rows:
		count = int(lesson_count or 0)
		current = best.get(student_id)
		if current is None or count > current[0] or (count == current[0] and teacher_id < current[1]):
			best[student_id] = (count, teacher_id)
	return {student_id: teacher_id for student_id, (_, teacher_id) in best.items()}


def student_teacher_name_map(db: Session) -> dict[int, str]:
	"""student_id -> öğretmen adı. Doğrudan atama yoksa ders öğretmeni kullanılır."""
	teachers = {teacher.id: teacher for teacher in db.query(models.Teacher).all()}
	direct = _direct_teacher_id_by_student(db)
	names: dict[int, str] = {}
	for student_id, teacher_id in direct.items():
		teacher = teachers.get(teacher_id)
		if not teacher:
			continue
		names[student_id] = display_teacher_name(teacher.first_name, teacher.last_name, teacher.id)
	for student_id, teacher_id in _lesson_teacher_id_by_student(db).items():
		if student_id in names:
			continue
		teacher = teachers.get(teacher_id)
		if not teacher:
			continue
		names[student_id] = display_teacher_name(teacher.first_name, teacher.last_name, teacher.id)
	return names


def payment_totals_by_teacher(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
	method: str | None = None,
) -> list[dict]:
	"""
	Öğretmene kayıtlı öğrencilerin tahsilat toplamları.
	Doğrudan öğretmeni olmayan öğrenci, dersindeki öğretmene yazılır.
	Hiç öğretmeni yoksa 'Atanmamış' altında toplanır.
	"""
	q = db.query(models.Payment.student_id, models.Payment.amount_try)
	if start_date:
		q = q.filter(models.Payment.payment_date >= start_date)
	if end_date:
		q = q.filter(models.Payment.payment_date <= end_date)
	if method and method.strip():
		q = q.filter(models.Payment.method == method.strip())
	payments = q.all()
	if not payments:
		return []

	direct = _direct_teacher_id_by_student(db)
	missing_student_ids = sorted({student_id for student_id, _amount in payments if student_id not in direct})
	lesson_teachers = _lesson_teacher_id_by_student(db, missing_student_ids)
	teachers = {
		teacher.id: teacher
		for teacher in db.query(models.Teacher).filter(
			models.Teacher.id.in_(set(direct.values()) | set(lesson_teachers.values()) or {0})
		).all()
	}

	buckets: dict[int | None, dict] = {}
	for student_id, amount in payments:
		teacher_id = direct.get(student_id)
		if teacher_id is None:
			teacher_id = lesson_teachers.get(student_id)
		if teacher_id is not None and teacher_id not in teachers:
			teacher_id = None
		bucket = buckets.setdefault(teacher_id, {"total": 0.0, "count": 0})
		bucket["total"] += float(amount or 0)
		bucket["count"] += 1

	result = []
	for teacher_id, bucket in buckets.items():
		teacher = teachers.get(teacher_id) if teacher_id is not None else None
		if teacher:
			name = display_teacher_name(teacher.first_name, teacher.last_name, teacher.id)
		else:
			name = "Atanmamış"
		result.append({
			"teacher_id": teacher_id,
			"teacher_name": name,
			"total": bucket["total"],
			"count": bucket["count"],
		})
	result.sort(key=lambda x: (-x["total"], x["teacher_name"]))
	return result


def lesson_duration_hours(lesson) -> float:
	"""Ders süresi (saat). Saat bilgisi yoksa 1.0 kabul edilir."""
	start = getattr(lesson, "start_time", None)
	end = getattr(lesson, "end_time", None)
	if not start or not end:
		return 1.0
	start_m = start.hour * 60 + start.minute
	end_m = end.hour * 60 + end.minute
	diff = end_m - start_m
	if diff <= 0:
		return 1.0
	return round(diff / 60.0, 2)


def is_resim_course_name(course_name: str | None) -> bool:
	return (course_name or "").strip().casefold() == "resim"


def normalize_attendance_status_value(status: str | None) -> str:
	if status == "LATE":
		return "TELAFI"
	if status == "ABSENT":
		return "UNEXCUSED_ABSENT"
	return status or ""


TELAFI_ALINACAK_STATUS = "TELAFI_ALINACAK"
# Telafisi Alınacak seçeneği 24 Eylül 2026'da eklendi.
# Bu tarihten önceki Telafi kayıtları öğrencinin ders sayısıydı; öğretmene de yazılır.
# Bu tarihten sonraki Telafi yalnızca öğretmen puantajına girer. Öğrenci sayısı Telafisi Alınacak ile artar.
STUDENT_LEGACY_TELAFI_UNTIL = date(2026, 9, 23)
# Öğrencinin paket/ders sayısı: Geldi, Habersiz, Telafisi Alınacak
# ve 23 Eylül 2026 (dahil) öncesi Telafi.
STUDENT_LESSON_STATUSES = ("PRESENT", "UNEXCUSED_ABSENT", TELAFI_ALINACAK_STATUS)


def teacher_puantaj_lesson_credit(status: str | None, course_name: str | None) -> int:
	"""
	Öğretmen puantajı 'Toplam Ders' artışı (0 veya 1).
	Resim: yalnızca Geldi / Telafi.
	Diğer kurslar: Geldi / Telafi / Habersiz.
	Haberli ve Telafisi Alınacak öğretmen toplamına girmez.
	"""
	normalized = normalize_attendance_status_value(status)
	if normalized == TELAFI_ALINACAK_STATUS:
		return 0
	if is_resim_course_name(course_name):
		return 1 if normalized in ("PRESENT", "TELAFI") else 0
	if normalized in ("PRESENT", "TELAFI", "UNEXCUSED_ABSENT"):
		return 1
	return 0


def _marked_on_or_before(marked_at, cutoff: date) -> bool:
	if not marked_at:
		return False
	marked_date = marked_at.date() if hasattr(marked_at, "date") else marked_at
	return marked_date <= cutoff


def legacy_telafi_counts_for_student(status: str | None, marked_at) -> bool:
	"""23 Eylül 2026 ve öncesi Telafi, öğrenci ders sayısına dahildir."""
	normalized = normalize_attendance_status_value(status)
	return normalized == "TELAFI" and _marked_on_or_before(marked_at, STUDENT_LEGACY_TELAFI_UNTIL)


def student_countable_attendance_clause():
	"""Ödeme ve paket sayımında kullanılan yoklama filtresi."""
	legacy_telafi = and_(
		models.Attendance.status.in_(["TELAFI", "LATE"]),
		models.Attendance.marked_at.isnot(None),
		models.Attendance.marked_at <= datetime.combine(STUDENT_LEGACY_TELAFI_UNTIL, datetime.max.time()),
	)
	return or_(
		models.Attendance.status.in_(STUDENT_LESSON_STATUSES),
		legacy_telafi,
	)


def student_program_lesson_total(summary: dict | None, attendances=None) -> int:
	"""Öğrenci programındaki ders sayısı. Haberli Gelmedi ve 23 Eylül 2026 sonrası Telafi bu toplama eklenmez."""
	summary = summary or {}
	total = sum(int(summary.get(status, 0) or 0) for status in ("PRESENT", "UNEXCUSED_ABSENT", TELAFI_ALINACAK_STATUS))
	for att in attendances or []:
		if legacy_telafi_counts_for_student(getattr(att, "status", None), getattr(att, "marked_at", None)):
			total += 1
	return total


def build_teacher_pay_report(
	db: Session,
	*,
	start_date: date | None = None,
	end_date: date | None = None,
	teacher_id: int | None = None,
) -> dict:
	"""
	Öğretmen ders saat ücreti × işlenen ders.
	Resim dahil tüm öğretmenlerde sayım, puantaj 'Toplam Ders' ile birebir aynıdır
	(1 puantaj dersi = 1 saat birimi).
	"""
	teachers = list_teachers(db, active_only=True)
	if teacher_id:
		teachers = [t for t in teachers if t.id == teacher_id]

	q = (
		db.query(models.Attendance, models.Lesson, models.Course)
		.join(models.Lesson, models.Lesson.id == models.Attendance.lesson_id)
		.outerjoin(models.Course, models.Course.id == models.Lesson.course_id)
		.filter(models.Attendance.marked_at.isnot(None))
	)
	if teacher_id:
		q = q.filter(models.Lesson.teacher_id == teacher_id)
	else:
		teacher_ids = [t.id for t in teachers]
		if not teacher_ids:
			return {"rows": [], "totals": {"hours": 0.0, "amount": 0.0, "lessons": 0}}
		q = q.filter(models.Lesson.teacher_id.in_(teacher_ids))
	if start_date:
		q = q.filter(models.Attendance.marked_at >= datetime.combine(start_date, datetime.min.time()))
	if end_date:
		q = q.filter(models.Attendance.marked_at <= datetime.combine(end_date, datetime.max.time()))

	hours_by_teacher: dict[int, float] = {}
	lessons_by_teacher: dict[int, int] = {}
	for attendance, lesson, course in q.all():
		course_name = course.name if course else None
		credit = teacher_puantaj_lesson_credit(attendance.status, course_name)
		if credit <= 0:
			continue
		tid = lesson.teacher_id
		# Puantaj Toplam Ders ile birebir: 1 kredi = 1 saat birimi
		hours_by_teacher[tid] = hours_by_teacher.get(tid, 0.0) + float(credit)
		lessons_by_teacher[tid] = lessons_by_teacher.get(tid, 0) + credit

	rows = []
	total_hours = 0.0
	total_amount = 0.0
	total_lessons = 0
	for teacher in sorted(teachers, key=lambda t: ((t.first_name or ""), (t.last_name or ""))):
		hours = round(hours_by_teacher.get(teacher.id, 0.0), 2)
		lesson_count = lessons_by_teacher.get(teacher.id, 0)
		rate = float(teacher.hourly_rate_try) if teacher.hourly_rate_try is not None else None
		amount = round(hours * rate, 2) if rate is not None else None
		total_hours += hours
		total_lessons += lesson_count
		if amount is not None:
			total_amount += amount
		rows.append({
			"teacher_id": teacher.id,
			"teacher_name": f"{teacher.first_name} {teacher.last_name}",
			"is_active": bool(getattr(teacher, "is_active", True)),
			"hourly_rate_try": rate,
			"lessons": lesson_count,
			"hours": hours,
			"amount": amount,
		})

	return {
		"rows": rows,
		"totals": {
			"hours": round(total_hours, 2),
			"amount": round(total_amount, 2),
			"lessons": total_lessons,
		},
	}


def set_teacher_hourly_rate(db: Session, teacher_id: int, hourly_rate_try: float | None) -> bool:
	teacher = db.get(models.Teacher, teacher_id)
	if not teacher:
		return False
	teacher.hourly_rate_try = hourly_rate_try
	db.commit()
	return True


PACKAGE_LESSON_SIZE = 4
_PAYMENT_COUNTABLE_STATUSES = STUDENT_LESSON_STATUSES


def build_payment_package_details(
	db: Session,
	*,
	payment_start: date | None = None,
	payment_end: date | None = None,
	coverage_start: date | None = None,
	coverage_end: date | None = None,
	student_id: int | None = None,
	teacher_id: int | None = None,
) -> dict:
	"""
	Her ödeme = 4 derslik paket.
	Ödemeler kronolojik sırayla, sayılan yoklamalara (Geldi/Telafisi Alınacak/Habersiz) eşlenir.
	Böylece Ağustos tahsilatı Eylül derslerini kapsıyorsa ay bazında ayrıştırılır.
	"""
	teacher_names = student_teacher_name_map(db)

	# Paket sırası doğru olsun diye ilgili öğrencilerin TÜM ödemeleri alınır;
	# tarih filtresi satır seviyesinde uygulanır.
	candidate_q = db.query(models.Payment.student_id).join(models.Student)
	if student_id:
		candidate_q = candidate_q.filter(models.Payment.student_id == student_id)
	if teacher_id:
		candidate_q = candidate_q.join(
			models.TeacherStudent,
			models.TeacherStudent.student_id == models.Payment.student_id,
		).filter(models.TeacherStudent.teacher_id == teacher_id)
	if payment_start:
		candidate_q = candidate_q.filter(models.Payment.payment_date >= payment_start)
	if payment_end:
		candidate_q = candidate_q.filter(models.Payment.payment_date <= payment_end)
	student_ids = sorted({row[0] for row in candidate_q.distinct().all()})

	# Kapsam ayına göre ek öğrenci bul (tahsilat bu ayda olmasa da dersi bu ayda olan paketler)
	if coverage_start or coverage_end:
		att_q = db.query(models.Attendance.student_id).filter(
			student_countable_attendance_clause()
		)
		if coverage_start:
			att_q = att_q.filter(models.Attendance.marked_at >= datetime.combine(coverage_start, datetime.min.time()))
		if coverage_end:
			att_q = att_q.filter(models.Attendance.marked_at <= datetime.combine(coverage_end, datetime.max.time()))
		if student_id:
			att_q = att_q.filter(models.Attendance.student_id == student_id)
		if teacher_id:
			att_q = att_q.join(
				models.TeacherStudent,
				models.TeacherStudent.student_id == models.Attendance.student_id,
			).filter(models.TeacherStudent.teacher_id == teacher_id)
		student_ids = sorted(set(student_ids) | {row[0] for row in att_q.distinct().all()})

	if not student_ids:
		return {
			"rows": [],
			"monthly_compare": [],
			"totals": {
				"cash": 0.0,
				"accrued": 0.0,
				"prepaid": 0.0,
				"cross_month_packages": 0,
				"package_count": 0,
			},
			"package_size": PACKAGE_LESSON_SIZE,
		}

	all_payments = (
		db.query(models.Payment)
		.filter(models.Payment.student_id.in_(student_ids))
		.order_by(
			models.Payment.student_id.asc(),
			models.Payment.payment_date.asc(),
			models.Payment.id.asc(),
		)
		.all()
	)

	students_map = {
		s.id: s
		for s in db.scalars(select(models.Student).where(models.Student.id.in_(student_ids))).all()
	}

	attendances_by_student: dict[int, list] = {sid: [] for sid in student_ids}
	att_rows = (
		db.query(models.Attendance)
		.filter(
			models.Attendance.student_id.in_(student_ids),
			student_countable_attendance_clause(),
		)
		.order_by(models.Attendance.student_id.asc(), models.Attendance.marked_at.asc(), models.Attendance.id.asc())
		.all()
	)
	for att in att_rows:
		attendances_by_student.setdefault(att.student_id, []).append(att)

	payments_by_student: dict[int, list] = {}
	for p in all_payments:
		payments_by_student.setdefault(p.student_id, []).append(p)

	detail_rows: list[dict] = []

	for sid, payments in payments_by_student.items():
		student = students_map.get(sid)
		if not student:
			continue
		attendances = attendances_by_student.get(sid, [])
		teacher_name = teacher_names.get(sid) or "Atanmamış"

		for set_index, payment in enumerate(payments):
			amount = float(payment.amount_try or 0)
			unit = amount / PACKAGE_LESSON_SIZE if PACKAGE_LESSON_SIZE else amount
			start_idx = set_index * PACKAGE_LESSON_SIZE
			end_idx = start_idx + PACKAGE_LESSON_SIZE
			covered = attendances[start_idx:end_idx]
			unused_slots = PACKAGE_LESSON_SIZE - len(covered)

			lesson_entries = []
			month_split: dict[str, float] = {}
			for att in covered:
				lesson_day = att.marked_at.date() if att.marked_at else None
				ym = lesson_day.strftime("%Y-%m") if lesson_day else "—"
				month_split[ym] = month_split.get(ym, 0.0) + unit
				lesson_entries.append({
					"date": lesson_day.isoformat() if lesson_day else None,
					"status": att.status,
					"status_label": ATTENDANCE_STATUS_LABELS.get(att.status, att.status),
					"amount_share": round(unit, 2),
				})

			pay_ym = payment.payment_date.strftime("%Y-%m") if payment.payment_date else "—"
			if unused_slots > 0:
				prepaid_amount = unit * unused_slots
				month_split[f"{pay_ym} (bekleyen)"] = month_split.get(f"{pay_ym} (bekleyen)", 0.0) + prepaid_amount

			# Filtre: tahsilat tarihi
			if payment_start and payment.payment_date and payment.payment_date < payment_start:
				continue
			if payment_end and payment.payment_date and payment.payment_date > payment_end:
				continue
			# Filtre: kapsam ayı
			if coverage_start or coverage_end:
				in_coverage = False
				for entry in lesson_entries:
					if not entry["date"]:
						continue
					d = date.fromisoformat(entry["date"])
					if coverage_start and d < coverage_start:
						continue
					if coverage_end and d > coverage_end:
						continue
					in_coverage = True
					break
				if unused_slots > 0 and payment.payment_date:
					d = payment.payment_date
					ok = True
					if coverage_start and d < coverage_start:
						ok = False
					if coverage_end and d > coverage_end:
						ok = False
					if ok:
						in_coverage = True
				if not in_coverage:
					continue

			first_lesson = lesson_entries[0]["date"] if lesson_entries else None
			last_lesson = lesson_entries[-1]["date"] if lesson_entries else None
			if unused_slots == PACKAGE_LESSON_SIZE:
				coverage_label = "Henüz ders kullanılmadı (ön ödeme)"
			elif first_lesson and last_lesson:
				coverage_label = f"{first_lesson} - {last_lesson}"
				if unused_slots > 0:
					coverage_label += f" (+{unused_slots} ders bekliyor)"
			elif first_lesson:
				coverage_label = first_lesson
			else:
				coverage_label = "—"

			months_used = {e["date"][:7] for e in lesson_entries if e.get("date")}
			if payment.payment_date:
				months_used.add(payment.payment_date.strftime("%Y-%m"))
			crosses_month = len(months_used) > 1

			detail_rows.append({
				"payment_id": payment.id,
				"payment_date": payment.payment_date.isoformat() if payment.payment_date else None,
				"payment_month": pay_ym,
				"amount": amount,
				"method": payment.method,
				"note": payment.note,
				"student_id": sid,
				"student_name": f"{student.first_name} {student.last_name}",
				"teacher_name": teacher_name,
				"set_index": set_index + 1,
				"lessons_used": len(covered),
				"lessons_remaining": unused_slots,
				"coverage_label": coverage_label,
				"month_split": {k: round(v, 2) for k, v in month_split.items()},
				"lessons": lesson_entries,
				"crosses_month": crosses_month,
			})

	view_cash: dict[str, float] = {}
	view_accrual: dict[str, float] = {}
	view_prepaid: dict[str, float] = {}
	for row in detail_rows:
		pm = row["payment_month"]
		view_cash[pm] = view_cash.get(pm, 0.0) + row["amount"]
		for ym, val in row["month_split"].items():
			if "(bekleyen)" in ym:
				base = ym.replace(" (bekleyen)", "")
				view_prepaid[base] = view_prepaid.get(base, 0.0) + val
			else:
				view_accrual[ym] = view_accrual.get(ym, 0.0) + val

	all_months = sorted(set(view_cash) | set(view_accrual) | set(view_prepaid))
	monthly_compare = [
		{
			"month": m,
			"cash": round(view_cash.get(m, 0.0), 2),
			"accrued": round(view_accrual.get(m, 0.0), 2),
			"prepaid": round(view_prepaid.get(m, 0.0), 2),
			"delta": round(view_cash.get(m, 0.0) - view_accrual.get(m, 0.0), 2),
		}
		for m in all_months
	]

	return {
		"rows": detail_rows,
		"monthly_compare": monthly_compare,
		"totals": {
			"cash": round(sum(r["amount"] for r in detail_rows), 2),
			"accrued": round(sum(view_accrual.values()), 2),
			"prepaid": round(sum(view_prepaid.values()), 2),
			"cross_month_packages": sum(1 for r in detail_rows if r["crosses_month"]),
			"package_count": len(detail_rows),
		},
		"package_size": PACKAGE_LESSON_SIZE,
	}


def check_student_payment_status(db: Session, student_id: int):
	"""Öğrencinin ödeme durumunu kontrol eder - ödeme gerekip gerekmediğini döndürür"""
	from datetime import date
	today = date.today()
	
	# Öğrenci ders sayısı: Geldi, Habersiz, Telafisi Alınacak ve 23 Eylül 2026 öncesi Telafi.
	total_lessons = db.scalars(
		select(func.count(models.Attendance.id))
		.where(
			models.Attendance.student_id == student_id,
			student_countable_attendance_clause(),
		)
	).first() or 0
	
	# Öğrencinin ödemelerini getir
	payments = list_payments_by_student(db, student_id)
	total_paid_sets = len(payments)
	total_lessons = int(total_lessons or 0)
	
	# Ödeme gerekli sadece: hiç ödeme yok VEYA aldığı ders sayısı ödenen setlerin karşıladığı dersi geçti (12 derse gelmeden gerekli gösterme)
	# 3 set = 12 derse kadar; 8–9 ders alıp 3 set ödeyen öğrenci "gerekli" listesinde olmaz
	if total_paid_sets == 0:
		return True
	return total_lessons >= (total_paid_sets * 4)


def list_students_needing_payment(db: Session):
	"""Ödeme gerekli olan tüm öğrencileri listeler (sadece aktif öğrenciler)"""
	all_students = list_students(db, active_only=True)
	students_needing_payment = []
	
	for student in all_students:
		if check_student_payment_status(db, student.id):
			students_needing_payment.append(student)
	
	return students_needing_payment


ATTENDANCE_STATUS_LABELS = {
	"PRESENT": "Geldi",
	"UNEXCUSED_ABSENT": "Habersiz Gelmedi",
	"EXCUSED_ABSENT": "Haberli Gelmedi",
	"TELAFI": "Telafi",
	"TELAFI_ALINACAK": "Telafisi Alınacak",
}

ATTENDANCE_STATUS_SUMMARY_STYLES = {
	"PRESENT": {"bg": "#dcfce7", "color": "#15803d"},
	"UNEXCUSED_ABSENT": {"bg": "#fee2e2", "color": "#dc2626"},
	"EXCUSED_ABSENT": {"bg": "#ffedd5", "color": "#c2410c"},
	"TELAFI": {"bg": "#ede9fe", "color": "#6d28d9"},
	"TELAFI_ALINACAK": {"bg": "#fef08a", "color": "#854d0e"},
}

ATTENDANCE_STATUS_DATE_BADGE_STYLES = {
	"PRESENT": {"bg": "#dcfce7", "color": "#15803d", "border": "#86efac"},
	"UNEXCUSED_ABSENT": {"bg": "#fee2e2", "color": "#dc2626", "border": "#fca5a5"},
	"EXCUSED_ABSENT": {"bg": "#ffedd5", "color": "#c2410c", "border": "#fdba74"},
	"TELAFI": {"bg": "#ede9fe", "color": "#6d28d9", "border": "#c4b5fd"},
	"TELAFI_ALINACAK": {"bg": "#fef08a", "color": "#854d0e", "border": "#eab308"},
}


def normalize_attendance_status(status: str | None) -> str:
	if not status:
		return ""
	if status == "LATE":
		return "TELAFI"
	if status == "ABSENT":
		return "UNEXCUSED_ABSENT"
	return status


def summarize_student_attendances(attendances) -> tuple[dict[str, int], list[dict]]:
	counts = {key: 0 for key in ATTENDANCE_STATUS_LABELS}
	entries: list[dict] = []
	for att in attendances:
		if not att.marked_at:
			continue
		status = normalize_attendance_status(att.status)
		if status in counts:
			counts[status] += 1
		badge_style = ATTENDANCE_STATUS_DATE_BADGE_STYLES.get(
			status,
			{"bg": "#e0e7ff", "color": "#4338ca", "border": "#c7d2fe"},
		)
		entries.append({
			"date": att.marked_at.date(),
			"status": status,
			"label": ATTENDANCE_STATUS_LABELS.get(status, status or "-"),
			"badge_bg": badge_style["bg"],
			"badge_color": badge_style["color"],
			"badge_border": badge_style["border"],
		})
	entries.sort(key=lambda item: item["date"])
	return counts, entries


WEEKDAY_MAP_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
VALID_PAYMENT_STATUS_FILTERS = frozenset({"needs_payment", "waiting", "paid"})
_ATTENDANCE_STATUSES_FOR_PAYMENT = STUDENT_LESSON_STATUSES


def payment_cycle_note(
	total_lessons: int,
	total_paid_sets: int,
	has_lesson_today: bool,
	status_filter: str = "needs_payment",
) -> str:
	"""Toplam dersin yanında, 4 derslik sete göre kısa not.

	Ödeme gerekli: set sınırı aşıldıysa kaç ders geçtiği, tam 4. derste ve
	bugün ders varsa ödeme uyarısı.
	Ödeme bekleniyor: ders sayısı (ödenen set × 4) − 1 ise ve bugün ders varsa mesaj uyarısı.
	"""
	if status_filter == "waiting":
		covered = total_paid_sets * PACKAGE_LESSON_SIZE
		on_last_prepaid_lesson = total_paid_sets > 0 and total_lessons == covered - 1
		if on_last_prepaid_lesson and has_lesson_today:
			return "ödeme mesajı gönder"
		return ""

	covered = total_paid_sets * PACKAGE_LESSON_SIZE
	overdue = total_lessons - covered
	if overdue > 0:
		return f"{overdue} ders geçmiş"
	if total_lessons > 0 and overdue == 0 and has_lesson_today:
		return "bugün ödeme gerekli"
	return ""


def classify_payment_status(total_lessons: int, total_paid_sets: int) -> dict:
	lessons_covered_by_payment = total_paid_sets * PACKAGE_LESSON_SIZE
	within_paid = total_paid_sets > 0 and total_lessons < lessons_covered_by_payment

	if total_paid_sets == 0:
		return {
			"payment_status": "⚠️ Ödeme Gerekli",
			"payment_status_class": "needs_payment",
			"needs_payment": True,
		}
	if total_lessons == 0:
		return {
			"payment_status": "✅ Ödendi",
			"payment_status_class": "paid",
			"needs_payment": False,
		}
	if within_paid:
		if total_lessons == lessons_covered_by_payment - 1:
			return {
				"payment_status": "⏳ Ödeme Bekleniyor",
				"payment_status_class": "waiting",
				"needs_payment": False,
			}
		return {
			"payment_status": "✅ Ödeme Yapıldı",
			"payment_status_class": "paid",
			"needs_payment": False,
		}
	return {
		"payment_status": "⚠️ Ödeme Gerekli",
		"payment_status_class": "needs_payment",
		"needs_payment": True,
	}


def _batch_attendance_counts(db: Session, student_ids: list[int]) -> dict[int, int]:
	if not student_ids:
		return {}
	rows = db.execute(
		select(models.Attendance.student_id, func.count(models.Attendance.id))
		.where(
			models.Attendance.student_id.in_(student_ids),
			student_countable_attendance_clause(),
		)
		.group_by(models.Attendance.student_id)
	).all()
	return {row[0]: int(row[1]) for row in rows}


def _batch_payment_counts(db: Session, student_ids: list[int]) -> dict[int, int]:
	if not student_ids:
		return {}
	rows = db.execute(
		select(models.Payment.student_id, func.count(models.Payment.id))
		.where(models.Payment.student_id.in_(student_ids))
		.group_by(models.Payment.student_id)
	).all()
	return {row[0]: int(row[1]) for row in rows}


def _batch_last_payment_dates(db: Session, student_ids: list[int]) -> dict[int, date]:
	if not student_ids:
		return {}
	rows = db.execute(
		select(models.Payment.student_id, func.max(models.Payment.payment_date))
		.where(models.Payment.student_id.in_(student_ids))
		.group_by(models.Payment.student_id)
	).all()
	return {row[0]: row[1] for row in rows}


def _load_lesson_days_courses_for_students(
	db: Session,
	student_ids: list[int],
	weekday_map: list[str] | None = None,
) -> tuple[dict[int, set], dict[int, set]]:
	if not student_ids:
		return {}, {}

	from sqlalchemy.orm import joinedload

	weekday_map = weekday_map or WEEKDAY_MAP_TR
	lesson_days_by_student: dict[int, set] = {sid: set() for sid in student_ids}
	lesson_courses_by_student: dict[int, set] = {sid: set() for sid in student_ids}

	lesson_student_rows = db.scalars(
		select(models.LessonStudent).where(models.LessonStudent.student_id.in_(student_ids))
	).all()
	linked_lesson_ids = {row.lesson_id for row in lesson_student_rows}
	lessons_by_id = {
		l.id: l for l in db.scalars(
			select(models.Lesson)
			.where(models.Lesson.id.in_(linked_lesson_ids))
			.options(joinedload(models.Lesson.course))
		).all()
	} if linked_lesson_ids else {}

	for row in lesson_student_rows:
		lesson = lessons_by_id.get(row.lesson_id)
		if not lesson:
			continue
		if getattr(lesson, "lesson_date", None):
			try:
				wd_idx = lesson.lesson_date.weekday()
				if 0 <= wd_idx < len(weekday_map):
					lesson_days_by_student[row.student_id].add(weekday_map[wd_idx])
			except Exception:
				pass
		if lesson.course and lesson.course.name:
			lesson_courses_by_student[row.student_id].add(lesson.course.name)

	return lesson_days_by_student, lesson_courses_by_student


def build_payment_status_list(
	db: Session,
	*,
	status_filter: str,
	payment_day: str | None = None,
	include_staff_fields: bool = False,
) -> tuple[list[dict], dict[int, dict]]:
	status_filter = (status_filter or "").strip().lower()
	if status_filter not in VALID_PAYMENT_STATUS_FILTERS:
		return [], {}

	all_students = list_students(db, active_only=True)
	if not all_students:
		return [], {}

	student_ids = [s.id for s in all_students]
	attendance_counts = _batch_attendance_counts(db, student_ids)
	payment_counts = _batch_payment_counts(db, student_ids)
	last_payment_by_student = _batch_last_payment_dates(db, student_ids) if include_staff_fields else {}

	candidates: list[dict] = []
	for student in all_students:
		total_lessons = attendance_counts.get(student.id, 0)
		total_paid_sets = payment_counts.get(student.id, 0)
		info = classify_payment_status(total_lessons, total_paid_sets)
		if info["payment_status_class"] != status_filter:
			continue

		item = {
			"student": student,
			"needs_payment": info["needs_payment"],
			"payment_status": info["payment_status"],
			"payment_status_class": info["payment_status_class"],
		}
		if include_staff_fields:
			item.update({
				"total_lessons": total_lessons,
				"expected_paid_sets": (total_lessons // 4) + 1,
				"total_paid_sets": total_paid_sets,
				"last_payment_date": last_payment_by_student.get(student.id),
			})
		candidates.append(item)

	if not candidates:
		return [], {}

	candidate_ids = [item["student"].id for item in candidates]
	lesson_days_by_student, lesson_courses_by_student = _load_lesson_days_courses_for_students(
		db, candidate_ids
	)

	payment_day_clean = (payment_day or "").strip()
	students_needing_payment_lessons: dict[int, dict] = {}
	payment_status_list: list[dict] = []

	for item in candidates:
		student = item["student"]
		lesson_days = lesson_days_by_student.get(student.id, set())
		lesson_courses = lesson_courses_by_student.get(student.id, set())

		if payment_day_clean and payment_day_clean not in lesson_days:
			continue

		lesson_days_str = ", ".join(sorted(lesson_days)) if lesson_days else "-"
		lesson_courses_str = ", ".join(sorted(lesson_courses)) if lesson_courses else "-"
		if include_staff_fields and status_filter in ("needs_payment", "waiting"):
			today_name = WEEKDAY_MAP_TR[date.today().weekday()]
			item["payment_cycle_note"] = payment_cycle_note(
				int(item.get("total_lessons") or 0),
				int(item.get("total_paid_sets") or 0),
				today_name in lesson_days,
				status_filter,
			)
		students_needing_payment_lessons[student.id] = {
			"lesson_days": lesson_days_str,
			"lesson_courses": lesson_courses_str,
			"lesson_days_set": lesson_days,
		}
		item["lesson_days"] = lesson_days_str
		item["lesson_days_set"] = lesson_days
		item["lesson_courses"] = lesson_courses_str
		payment_status_list.append(item)

	payment_status_list.sort(
		key=lambda x: (
			(x["student"].first_name or "").lower(),
			(x["student"].last_name or "").lower(),
		)
	)
	return payment_status_list, students_needing_payment_lessons


# Invoices
def create_invoice(db: Session, data: schemas.InvoiceCreate):
    invoice = models.Invoice(**data.model_dump())
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


def list_invoices(db: Session, status: str | None = None):
    stmt = select(models.Invoice)
    if status:
        stmt = stmt.where(models.Invoice.status == status)
    return db.scalars(stmt.order_by(models.Invoice.due_date.asc())).all()


def list_invoices_by_student(db: Session, student_id: int):
    stmt = select(models.Invoice).where(models.Invoice.student_id == student_id).order_by(models.Invoice.due_date.asc())
    return db.scalars(stmt).all()


def mark_overdue_invoices(db: Session):
    from datetime import date
    # naive bulk update
    items = db.scalars(select(models.Invoice).where(models.Invoice.status == "PENDING", models.Invoice.due_date < date.today())).all()
    updated = 0
    for inv in items:
        inv.status = "OVERDUE"
        updated += 1
    if updated:
        db.commit()
    return updated


def get_attendance_report_by_teacher(
    db: Session,
    teacher_id: int | None = None,
    student_id: int | None = None,
    course_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    status: str | None = None,
    student_name: str | None = None,
    include_telafi_alinacak: bool = False,
):
    """Öğretmenlere göre yoklama raporu oluşturur. Filtreleme parametreleri ile çalışır."""
    from sqlalchemy.orm import joinedload

    status_filter = (status or "").strip().upper()

    if teacher_id:
        teachers = [db.get(models.Teacher, teacher_id)] if db.get(models.Teacher, teacher_id) else []
    else:
        teachers = list_teachers(db)
    report = []

    for teacher in teachers:
        if not teacher:
            continue
        lessons = list_lessons_by_teacher(db, teacher.id)
        lesson_ids = [lesson.id for lesson in lessons]

        attendances = []
        if lesson_ids:
            stmt = select(models.Attendance).where(
                models.Attendance.lesson_id.in_(lesson_ids)
            )
            if student_id:
                stmt = stmt.where(models.Attendance.student_id == student_id)
            if status_filter:
                stmt = stmt.where(attendance_status_filter(status_filter))
            attendances = db.scalars(stmt).all()

            if course_id or start_date or end_date:
                lesson_map = {
                    l.id: l for l in db.scalars(
                        select(models.Lesson).where(models.Lesson.id.in_({a.lesson_id for a in attendances}))
                    ).all()
                } if attendances else {}
                filtered_attendances = []
                for att in attendances:
                    lesson = lesson_map.get(att.lesson_id)
                    if not lesson:
                        continue
                    if course_id and lesson.course_id != course_id:
                        continue
                    if start_date:
                        if not att.marked_at or att.marked_at.date() < start_date:
                            continue
                    if end_date:
                        if not att.marked_at or att.marked_at.date() > end_date:
                            continue
                    filtered_attendances.append(att)
                attendances = filtered_attendances

        lesson_map = {
            l.id: l for l in db.scalars(
                select(models.Lesson)
                .where(models.Lesson.id.in_({a.lesson_id for a in attendances}))
                .options(joinedload(models.Lesson.course))
            ).all()
        } if attendances else {}
        student_map = {
            s.id: s for s in db.scalars(
                select(models.Student).where(models.Student.id.in_({a.student_id for a in attendances}))
            ).all()
        } if attendances else {}

        if student_name and student_name.strip() and not student_id:
            attendances = [
                att for att in attendances
                if (stu := student_map.get(att.student_id))
                and student_name_matches_prefix(f"{stu.first_name} {stu.last_name}", student_name)
            ]

        student_stats = {}
        for att in attendances:
            lesson = lesson_map.get(att.lesson_id)
            att_student_id = att.student_id
            status = normalize_attendance_status_value(att.status)
            # Telafisi Alınacak toplam derse eklenmez. Öğretmen tablosunda ayrı sütunda görünür.
            if status == TELAFI_ALINACAK_STATUS and not include_telafi_alinacak and status_filter != TELAFI_ALINACAK_STATUS:
                continue
            if att_student_id not in student_stats:
                student = student_map.get(att_student_id)
                if not student:
                    continue
                student_stats[att_student_id] = {
                    "student": student,
                    "present": 0,
                    "excused_absent": 0,
                    "telafi_alinacak": 0,
                    "telafi": 0,
                    "unexcused_absent": 0,
                    "total": 0,
                    "dates": [],
                    "pending_attendance_ids": [],
                }
            
            # Yoklama zamanındaki tarihi kullan (marked_at)
            if att.marked_at:
                attendance_date = att.marked_at.date() if hasattr(att.marked_at, 'date') else att.marked_at
                date_str = attendance_date.strftime('%d.%m.%Y') if hasattr(attendance_date, 'strftime') else str(attendance_date)
            else:
                date_str = ''
            
            course_name = lesson.course.name if lesson and lesson.course else None
            is_resim_course = is_resim_course_name(course_name)
            # Öğretmen Toplam Ders artışı: Resim ve diğer kurslar için ortak kural
            lesson_count = teacher_puantaj_lesson_credit(status, course_name)
            
            if status == TELAFI_ALINACAK_STATUS:
                student_stats[att_student_id]["telafi_alinacak"] += 1
                student_stats[att_student_id]["dates"].append(date_str)
                student_stats[att_student_id]["pending_attendance_ids"].append(att.id)
            elif status == "PRESENT":
                student_stats[att_student_id]["present"] += lesson_count
                student_stats[att_student_id]["total"] += lesson_count
                student_stats[att_student_id]["dates"].append(date_str)
            elif status == "EXCUSED_ABSENT":
                # Haberli: öğrenci sütununda görünsün diye 1; öğretmen toplamına girmez (lesson_count=0)
                student_stats[att_student_id]["excused_absent"] += 1
                student_stats[att_student_id]["dates"].append(date_str)
            elif status == "TELAFI":
                student_stats[att_student_id]["telafi"] += lesson_count
                student_stats[att_student_id]["total"] += lesson_count
                student_stats[att_student_id]["dates"].append(date_str)
            elif status == "UNEXCUSED_ABSENT":
                # Resim: öğrenci sütununda görünür, öğretmen toplamına eklenmez
                # Diğer: hem sütun hem toplam
                if is_resim_course:
                    student_stats[att_student_id]["unexcused_absent"] += 1
                    student_stats[att_student_id]["dates"].append(date_str)
                else:
                    student_stats[att_student_id]["unexcused_absent"] += lesson_count
                    student_stats[att_student_id]["total"] += lesson_count
                    student_stats[att_student_id]["dates"].append(date_str)
        
        students_list = list(student_stats.values())
        if students_list or teacher_id:
            report.append({
                "teacher": teacher,
                "students": students_list
            })
    
    return report


