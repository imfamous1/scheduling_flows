#!/usr/bin/env python3
"""
Генератор расписания иностранного языка и физкультуры для 1-2 курсов.
Распределяет потоки по временным слотам с учётом всех ограничений.
"""

import pandas as pd
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional
import math

# --- Константы ---
DAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб']
DAY_NAMES_FULL = {
    'Пн': 'Понедельник', 'Вт': 'Вторник', 'Ср': 'Среда',
    'Чт': 'Четверг', 'Пт': 'Пятница', 'Сб': 'Суббота'
}
TIME_SLOTS = ['8:30', '10:05', '11:40', '13:45', '15:20', '16:55', '18:30']
FRIDAY_FIRST_SLOT = '10:05'  # В пятницу нет 8:30
# Лимит на иностранный язык: общая сумма у обеих кафедр не более 150 человек в слот
FL_TOTAL_LIMIT = 150

# Кафедры по институтам
KAISHEVA_INSTITUTES = {'ИИТА', 'ИГД', 'ИФСТЗ', 'ИЭСТ', 'ИБК'}
KLIMOVA_INSTITUTES = {'ИПХЭ', 'ИТМ', 'ИДК', 'ИПИ', 'ИДИ', 'ИДПС'}



# Направление -> институт (для детекции смешанных потоков)
DIRECTION_TO_INSTITUTE = {
    'МД': 'ИИТА', 'ХД': 'ИПХЭ', 'ТД': 'ИТМ', 'ЭД': 'ИЭСТ', 'СД': 'ИБК',
    'ГД': 'ИГД', 'ОД': 'ИДК', 'ИД': 'ИПИ', 'ДД': 'ИДИ', 'АД': 'ИДПС',
    'ФД': 'ИФСТЗ', 'ФДП': 'ИФСТЗ', 'СДП': 'ИБК',
}


@dataclass
class Stream:
    """Поток - набор групп, идущих вместе."""
    id: int
    groups_str: str
    groups: list[str]
    size: int
    course: int
    institute: str
    teacher: str  # 'Kайшева' or 'Климова'
    forbidden_days: set[str] = field(default_factory=set)
    must_saturday: bool = False
    linked_stream: Optional['Stream'] = None  # Смешанный поток — ставить одновременно

    def __hash__(self):
        return hash(self.id)


def parse_contingent(path: str) -> dict[str, int]:
    """Парсит контингент. Размер = H+I+J+K (cols 7-10) или Итого(col 11)."""
    df = pd.read_excel(path, header=None)
    sizes = {}
    for i in range(len(df)):
        row = df.iloc[i]
        course = row[6]
        if pd.notna(course) and course in [1, 2]:
            gr = row[7]
            if pd.notna(gr) and str(gr).strip():
                gr_str = str(gr).strip()
                itogo = pd.to_numeric(row[11], errors='coerce')
                if pd.notna(itogo) and itogo > 0:
                    sizes[gr_str] = int(itogo)
                else:
                    vals = [pd.to_numeric(row[j], errors='coerce') for j in (7, 8, 9, 10)]
                    total = sum(0 if (v is None or (isinstance(v, float) and math.isnan(v))) else int(v) for v in vals)
                    if total > 0:
                        sizes[gr_str] = total
    return sizes


# Связи: (ФД_поток, основной_поток) — ставить одновременно.
# ФД переданы на другую кафедру: когда с ХД (Климова), оба идут к Климовой на ин.яз.
STREAM_LINKS = {
    '2-ФД-2': '2-ЭД-4,20,37',   # оба Kайшева — объединяем
    '2-ФД-6': '2-ХД-16,1,17',   # ФД передан Климовой — оба к Климовой
    '2-ФД-7': '2-ЭД-3,10,2,28', # оба Kайшева
    '1-ФД-6,5': '1-ХД-1,7',     # ФД передан Климовой — оба к Климовой
    '1-ФДП-9': '1-ЭД-4,20,37',  # в один день — объединяем (оба Kайшева)
    '1-ФД-7': '1-ЭД-28,33,34',  # оба Kайшева
}
# ФД с ХД — переданы на кафедру Климовой (английский в одно время с ХД)
FD_TRANSFERRED_TO_KLIMOVA = {'2-ФД-6', '1-ФД-6,5'}


def _get_teacher_for_groups(groups_str: str, default_institute: str) -> tuple[str, bool]:
    """По группам определяет кафедру. Возвращает (teacher, is_mixed)."""
    teachers = set()
    for part in re.split(r'[,+\s]+', groups_str):
        m = re.search(r'\d-(\w+?)-\d', part)
        if m:
            direction = m.group(1)
            inst = DIRECTION_TO_INSTITUTE.get(direction, default_institute)
            t = 'Kайшева' if inst in KAISHEVA_INSTITUTES else ('Климова' if inst in KLIMOVA_INSTITUTES else '')
            if t:
                teachers.add(t)
    if len(teachers) >= 2:
        return ('Kайшева', True)
    default_t = 'Kайшева' if default_institute in KAISHEVA_INSTITUTES else 'Климова'
    return ('Kайшева' if 'Kайшева' in teachers else ('Климова' if 'Климова' in teachers else default_t), False)


def get_streams_from_excel(path: str, group_sizes: dict) -> tuple[list[Stream], list[tuple[Stream, Stream]]]:
    """
    Читает потоки. Возвращает (streams, linked_pairs).
    linked_pairs — смешанные потоки (разные кафедры), ставить одновременно.
    Одинаковая кафедра (ФД+ЭД) — объединяем в один поток.
    """
    df = pd.read_excel(path, header=None)
    raw_streams = []
    for i in range(1, len(df)):
        row = df.iloc[i]
        teacher_cell = str(row[1]) if len(row) > 1 else ''
        institute = str(row[2]).strip() if len(row) > 2 else ''
        course_val = row[4] if len(row) > 4 else None
        groups_str = str(row[5]).strip() if len(row) > 5 else ''
        size_val = row[6] if len(row) > 6 else 0
        note = str(row[8]) if len(row) > 8 else ''
        if not groups_str or groups_str == 'nan':
            continue
        try:
            course = int(float(course_val)) if pd.notna(course_val) else None
        except (ValueError, TypeError):
            continue
        if course not in [1, 2]:
            continue
        size = int(float(size_val)) if pd.notna(size_val) and size_val != '' else 0
        groups = []
        for part in re.split(r'[,+]', groups_str):
            part = part.strip()
            if re.search(r'\d-\w+', part):
                groups.append(part)
        if size == 0 and groups:
            size = sum(group_sizes.get(g, 0) for g in groups)
        teacher, is_mixed = _get_teacher_for_groups(groups_str, institute)
        if not teacher and 'айшева' in teacher_cell.lower():
            teacher = 'Kайшева'
        elif not teacher:
            teacher = 'Климова'
        forbidden = set()
        if '1-АД' in groups_str:
            forbidden.update(['Вт', 'Пт'])
        if '2-АД' in groups_str:
            forbidden.update(['Пн', 'Чт'])
        must_sat = 'ИД-6' in groups_str or 'ИД-7' in groups_str
        raw_streams.append(Stream(
            id=i,
            groups_str=groups_str,
            groups=groups,
            size=size,
            course=course,
            institute=institute,
            teacher=teacher,
            forbidden_days=forbidden,
            must_saturday=must_sat,
            linked_stream=None
        ))
    by_groups = {s.groups_str: s for s in raw_streams}
    used_ids = set()
    result = []
    linked_pairs = []
    for s in raw_streams:
        if s.id in used_ids:
            continue
        main_gr = None
        fd_gr = None
        for fd_key, main_key in STREAM_LINKS.items():
            if main_key == s.groups_str and fd_key in by_groups:
                main_gr = s
                fd_gr = by_groups[fd_key]
                break
        if main_gr and fd_gr and fd_gr.id not in used_ids:
            used_ids.add(main_gr.id)
            used_ids.add(fd_gr.id)
            if main_gr.teacher != fd_gr.teacher:
                linked_pairs.append((fd_gr, main_gr))
            else:
                merged = Stream(
                    id=main_gr.id,
                    groups_str=main_gr.groups_str + ' ' + fd_gr.groups_str,
                    groups=main_gr.groups + fd_gr.groups,
                    size=main_gr.size + fd_gr.size,
                    course=main_gr.course,
                    institute=main_gr.institute,
                    teacher=main_gr.teacher,
                    forbidden_days=main_gr.forbidden_days | fd_gr.forbidden_days,
                    must_saturday=main_gr.must_saturday or fd_gr.must_saturday,
                    linked_stream=None
                )
                result.append(merged)
            continue
        result.append(s)
    return result, linked_pairs


def get_slots_for_day(day: str) -> list[str]:
    """Возвращает временные слоты для дня. В пятницу нет 8:30."""
    if day == 'Пт':
        idx = TIME_SLOTS.index(FRIDAY_FIRST_SLOT)
        return TIME_SLOTS[idx:]
    return list(TIME_SLOTS)


def _get_common_slots(day1: str, day2: str) -> list[str]:
    """Общие слоты для пары дней (пятница ограничена)."""
    s1 = set(get_slots_for_day(day1))
    s2 = set(get_slots_for_day(day2))
    return sorted(s1 & s2, key=TIME_SLOTS.index)


def allocate_greedy(streams: list[Stream], linked_pairs: list[tuple[Stream, Stream]]) -> dict:
    """
    Распределение с РАЗНЫМИ ДНЯМИ: физра и ин.яз у потока в разные дни.
    Пары дней (D1, D2): слот (D1,T) и (D2,T). A: PE на D1, FL на D2. B: PE на D2, FL на D1.
    Смешанные потоки (linked_pairs) — ставить одновременно, разделять по кафедрам при отображении.
    """
    schedule = {}
    used = set()
    day_pairs = [('Пн', 'Вт'), ('Вт', 'Ср'), ('Ср', 'Чт'), ('Чт', 'Пт'), ('Пт', 'Сб')]

    sat_streams = [s for s in streams if s.must_saturday]
    other_streams = [s for s in streams if not s.must_saturday]
    sat_linked = [(a, b) for a, b in linked_pairs if a.must_saturday or b.must_saturday]
    other_linked = [(a, b) for a, b in linked_pairs if not (a.must_saturday or b.must_saturday)]
    sat_units = [('linked', p) for p in sat_linked] + [('single', s) for s in sat_streams]
    other_units = [('linked', p) for p in other_linked] + [('single', s) for s in other_streams]

    def unit_size(u) -> int:
        if u[0] == 'single':
            return u[1].size
        return u[1][0].size + u[1][1].size

    def unit_forbidden(u) -> set:
        if u[0] == 'single':
            return u[1].forbidden_days
        return u[1][0].forbidden_days | u[1][1].forbidden_days

    def unit_ids(u) -> set:
        if u[0] == 'single':
            return {u[1].id}
        return {u[1][0].id, u[1][1].id}

    def add_to_fl(unit, fl_k: list, fl_kl: list):
        if unit[0] == 'single':
            s = unit[1]
            (fl_k if s.teacher == 'Kайшева' else fl_kl).append(s)
        else:
            sk, skl = unit[1]
            fd_key = sk.groups_str if 'ФД' in sk.groups_str else skl.groups_str
            if fd_key in FD_TRANSFERRED_TO_KLIMOVA:
                fl_kl.append(sk)
                fl_kl.append(skl)
            else:
                fl_k.append(sk)
                fl_kl.append(skl)

    def add_to_pe(unit, pe: list):
        if unit[0] == 'single':
            pe.append(unit[1])
        else:
            pe.extend(unit[1])

    used_slots = set()
    for day1, day2 in day_pairs:
        pool = sat_units if day2 == 'Сб' else other_units
        slots = _get_common_slots(day1, day2)
        for time in slots:
            if (day1, time) in used_slots or (day2, time) in used_slots:
                continue
            grp_a_k, grp_a_kl = [], []
            grp_b_k, grp_b_kl = [], []
            sum_a, sum_b = 0, 0
            for u in pool:
                if unit_ids(u) & used:
                    continue
                if day1 in unit_forbidden(u) or day2 in unit_forbidden(u):
                    continue
                sz = unit_size(u)
                if sum_a + sz <= FL_TOTAL_LIMIT and sum_a <= sum_b:
                    add_to_fl(u, grp_a_k, grp_a_kl)
                    sum_a += sz
                    used |= unit_ids(u)
                elif sum_b + sz <= FL_TOTAL_LIMIT:
                    add_to_fl(u, grp_b_k, grp_b_kl)
                    sum_b += sz
                    used |= unit_ids(u)
                elif sum_a + sz <= FL_TOTAL_LIMIT:
                    add_to_fl(u, grp_a_k, grp_a_kl)
                    sum_a += sz
                    used |= unit_ids(u)
            if grp_a_k or grp_a_kl or grp_b_k or grp_b_kl:
                used_slots.add((day1, time))
                used_slots.add((day2, time))
                pe_day1 = grp_b_k + grp_b_kl
                pe_day2 = grp_a_k + grp_a_kl
                schedule[(day1, time)] = {'pe': pe_day1, 'fl_k': grp_a_k, 'fl_kl': grp_a_kl}
                schedule[(day2, time)] = {'pe': pe_day2, 'fl_k': grp_b_k, 'fl_kl': grp_b_kl}
    return schedule


def format_streams(streams: list[Stream]) -> str:
    return ' '.join(s.groups_str for s in streams)


def export_schedule(schedule: dict, output_path: str):
    """Экспорт в Excel по образцу ин яз 2 пг.xlsx."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Расписание"
    headers = ['', '', 'ФИЗКУЛЬТУРА', '', 'ИНОСТРАННЫЙ ЯЗЫК (Кайшева)', '', 'ИНОСТРАННЫЙ ЯЗЫК (Климова)', '', '']
    ws.append(headers)
    day_names_vis = {
        'Пн': 'Понедельник', 'Вт': 'В т о р н и к', 'Ср': 'С р е д а',
        'Чт': 'Ч е т в е р г', 'Пт': 'П я т н и ц а', 'Сб': 'С у б б о т а'
    }
    prev_day = None
    for day in ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб']:
        slots = get_slots_for_day(day)
        for time in slots:
            key = (day, time)
            data = schedule.get(key, {'pe': [], 'fl_k': [], 'fl_kl': []})
            day_col = day_names_vis[day] if prev_day != day else ''
            pe_str = format_streams(data['pe']) if data['pe'] else ''
            fl_k_str = format_streams(data['fl_k']) if data['fl_k'] else ''
            fl_kl_str = format_streams(data['fl_kl']) if data['fl_kl'] else ''
            pe_size = sum(s.size for s in data['pe']) if data['pe'] else ''
            fl_k_size = sum(s.size for s in data['fl_k']) if data['fl_k'] else 0
            fl_kl_size = sum(s.size for s in data['fl_kl']) if data['fl_kl'] else 0
            total_fl = (fl_k_size + fl_kl_size) if (data['fl_k'] or data['fl_kl']) else ''
            ws.append([day_col, time, pe_str, pe_size, fl_k_str, fl_k_size, fl_kl_str, fl_kl_size, total_fl])
            prev_day = day
    wb.save(output_path)


def main():
    import os
    base = os.path.dirname(os.path.abspath(__file__))
    contingent_path = os.path.join(base, 'контингент 26-27.xlsx')
    streams_path = os.path.join(base, 'потоки_этап1.xlsx')
    output_path = os.path.join(base, 'расписание_итог.xlsx')
    group_sizes = parse_contingent(contingent_path)
    streams, linked_pairs = get_streams_from_excel(streams_path, group_sizes)
    print(f"Загружено {len(group_sizes)} групп, {len(streams)} потоков, {len(linked_pairs)} смешанных пар")
    schedule = allocate_greedy(streams, linked_pairs)
    placed = sum(1 for k, v in schedule.items() if v['pe'] or v['fl_k'] or v['fl_kl'])
    print(f"Слотов заполнено: {placed}")
    export_schedule(schedule, output_path)
    print(f"Сохранено: {output_path}")


if __name__ == '__main__':
    main()
