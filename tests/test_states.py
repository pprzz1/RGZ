from datetime import datetime, timezone
from itertools import permutations, product
from types import SimpleNamespace
import unittest

from app.constants import DETAIL_FIELDS, ROLES, STATUSES
from app.errors import ApiError
from app.states import get_state


# создаем объект записи для проверки без базы
def appointment(status="new", **changes):
    values = {
        "status": status,
        "patient_name": "Иван Иванов",
        "contact": "+7 900 000-00-00",
        "specialty": "Терапия",
        "doctor_name": "Петров П. П.",
        "requested_at": datetime(2026, 12, 24, 10, tzinfo=timezone.utc),
        "reason": "Плановый приём",
        "slot_available": None,
        "doctor_available": None,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def apply(item, action, role, **fields):
    get_state(item.status).apply(item, action, role, fields)


class StateTests(unittest.TestCase):
    def assert_error(self, code, item, action, role, **fields):
        saved = vars(item).copy()
        with self.assertRaises(ApiError) as caught:
            apply(item, action, role, **fields)
        self.assertEqual(caught.exception.status_code, code)
        self.assertTrue(caught.exception.error)
        self.assertTrue(caught.exception.detail)
        self.assertEqual(saved, vars(item))

    def test_one_state_class_per_status_and_available_actions(self):
        expected = {
            "new": {"registry": {"check_data"}, "patient": {"cancel"}},
            "awaiting_clarification": {
                "patient": {"resubmit", "cancel"}, "system": {"expire"},
            },
            "under_review": {
                "registry": {"check_slot"}, "doctor": {"check_doctor"}, "patient": {"cancel"},
            },
            "reviewed": {"system": {"confirm", "reject"}, "patient": {"cancel"}},
        }
        self.assertEqual(len({type(get_state(s)) for s in STATUSES}), len(STATUSES))
        for status in STATUSES:
            for role in ROLES:
                with self.subTest(status=status, role=role):
                    actions = get_state(status).available_actions(role)
                    self.assertIsInstance(actions, list)
                    self.assertEqual(len(actions), len(set(actions)))
                    self.assertEqual(set(actions), expected.get(status, {}).get(role, set()))

    def test_full_and_incomplete_data(self):
        item = appointment(slot_available=True, doctor_available=False)
        apply(item, "check_data", "registry")
        self.assertEqual(item.status, "under_review")
        self.assertIsNone(item.slot_available)
        self.assertIsNone(item.doctor_available)
        for field in DETAIL_FIELDS:
            with self.subTest(field=field):
                item = appointment(**{field: None})
                apply(item, "check_data", "registry")
                self.assertEqual(item.status, "awaiting_clarification")
        item = appointment(specialty="   ")
        apply(item, "check_data", "registry")
        self.assertEqual(item.status, "awaiting_clarification")

    def test_resubmission_rechecks_data_and_resets_results(self):
        item = appointment("awaiting_clarification", specialty=None, reason=None,
                           slot_available=True, doctor_available=False)
        apply(item, "resubmit", "patient", specialty="Терапия")
        self.assertEqual(item.status, "new")
        self.assertEqual(item.specialty, "Терапия")
        self.assertIsNone(item.reason)
        self.assertIsNone(item.slot_available)
        self.assertIsNone(item.doctor_available)
        apply(item, "check_data", "registry")
        self.assertEqual(item.status, "awaiting_clarification")
        apply(item, "resubmit", "patient", doctor_name="Сидоров", reason="Повторный приём")
        self.assertEqual(item.doctor_name, "Сидоров")
        self.assertEqual(item.reason, "Повторный приём")
        apply(item, "check_data", "registry")
        self.assertEqual(item.status, "under_review")

    def test_parallel_checks_all_eight_paths_and_disallowed_repeat(self):
        reviewers = {
            "check_slot": ("registry", "slot_available"),
            "check_doctor": ("doctor", "doctor_available"),
        }
        for order, flags in product(permutations(reviewers), product((False, True), repeat=2)):
            with self.subTest(order=order, flags=flags):
                item = appointment("under_review")
                results = dict(zip(reviewers, flags))
                first, second = order
                role, field = reviewers[first]
                apply(item, first, role, **{field: results[first]})
                self.assertEqual(item.status, "under_review")
                self.assertIs(getattr(item, field), results[first])
                self.assert_error(422, item, first, role, **{field: not results[first]})
                role, field = reviewers[second]
                apply(item, second, role, **{field: results[second]})
                self.assertEqual(item.status, "reviewed")
                self.assertIs(item.slot_available, results["check_slot"])
                self.assertIs(item.doctor_available, results["check_doctor"])
                allowed = "confirm" if all(flags) else "reject"
                forbidden = "reject" if allowed == "confirm" else "confirm"
                self.assert_error(422, item, forbidden, "system")
                apply(item, allowed, "system")
                self.assertEqual(item.status, "confirmed" if all(flags) else "rejected")

    def test_cancel_from_every_active_status_and_timeout(self):
        for status in ("new", "awaiting_clarification", "under_review", "reviewed"):
            with self.subTest(status=status):
                item = appointment(status)
                apply(item, "cancel", "patient")
                self.assertEqual(item.status, "cancelled")
        item = appointment("awaiting_clarification")
        apply(item, "expire", "system")
        self.assertEqual(item.status, "expired")

    def test_forbidden_role_and_actions_in_wrong_state(self):
        self.assert_error(403, appointment(), "check_data", "patient")
        self.assert_error(403, appointment(), "check_data", "anonymous")
        self.assert_error(403, appointment(), "cancel", "registry")
        self.assert_error(403, appointment("awaiting_clarification"), "resubmit", "registry",
                          reason="Исправление")
        self.assert_error(403, appointment("under_review"), "check_doctor", "registry",
                          doctor_available=True)
        self.assert_error(403, appointment("reviewed"), "confirm", "doctor")
        self.assert_error(409, appointment(), "expire", "system")
        self.assert_error(409, appointment("new"), "nonexistent", "patient")
        self.assert_error(409, appointment("under_review"), "check_data", "registry")

    def test_terminal_states_have_no_outgoing_actions(self):
        all_actions = ("check_data", "resubmit", "expire", "check_slot", "check_doctor",
                       "confirm", "reject", "cancel")
        for status in ("expired", "confirmed", "rejected", "cancelled"):
            for action, role in product(all_actions, ROLES):
                with self.subTest(status=status, action=action, role=role):
                    self.assert_error(409, appointment(status), action, role)

    def test_action_payload_errors_do_not_mutate_record(self):
        self.assert_error(422, appointment(), "check_data", "registry", reason="Новое")
        self.assert_error(422, appointment(), "cancel", "patient", slot_available=None)
        waiting = appointment("awaiting_clarification")
        self.assert_error(422, waiting, "resubmit", "patient")
        self.assert_error(422, waiting, "resubmit", "patient", status="confirmed")
        self.assert_error(422, waiting, "resubmit", "patient",
                          reason="Новое", patient_name=None)
        self.assert_error(422, waiting, "resubmit", "patient", doctor_available=True)
        self.assert_error(422, waiting, "resubmit", "patient", contact=None)
        self.assert_error(422, waiting, "expire", "system", reason=None)
        for action, role, field in (
            ("check_slot", "registry", "slot_available"),
            ("check_doctor", "doctor", "doctor_available"),
        ):
            item = appointment("under_review")
            for invalid in (None, 0, "true"):
                self.assert_error(422, item, action, role, **{field: invalid})
            self.assert_error(422, item, action, role)
            self.assert_error(422, item, action, role, **{field: True, "reason": "Новое"})
        self.assert_error(422, appointment("reviewed", slot_available=True, doctor_available=True),
                          "confirm", "system", reason="Новое")
        self.assert_error(422, appointment("reviewed", slot_available=False, doctor_available=False),
                          "reject", "system", slot_available=True)

    def test_resubmit_accepts_nullable_detail_and_leaves_existing_value(self):
        item = appointment("awaiting_clarification")
        apply(item, "resubmit", "patient", specialty=None)
        self.assertIsNone(item.specialty)
        self.assertEqual(item.patient_name, "Иван Иванов")
        self.assertEqual(item.status, "new")

    def test_unknown_status_is_not_silently_accepted(self):
        with self.assertRaises(ValueError):
            get_state("nonexistent")
