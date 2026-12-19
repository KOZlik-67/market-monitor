from aiogram.fsm.state import State, StatesGroup


class AddSearch(StatesGroup):
    name = State()
    query = State()
    minimum = State()
    maximum = State()
    stop_words = State()


class EditSearch(StatesGroup):
    stop_words = State()


class TimerSettings(StatesGroup):
    hours = State()
