"""The tests of the shop: its real window, around the program that was packed."""

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as condition
from selenium.webdriver.support.ui import WebDriverWait


def text_is(driver, element, text):
    WebDriverWait(driver, 10).until(
        condition.text_to_be_present_in_element((By.ID, element), text)
    )


def test_a_sale_is_there_the_next_day(desktop):
    driver = desktop.open()
    text_is(driver, "count", "0")
    driver.find_element(By.ID, "sell").click()
    text_is(driver, "count", "1")
    desktop.close()

    text_is(desktop.open(), "count", "1")


def test_the_scale_weighs(desktop):
    driver = desktop.open()
    driver.find_element(By.ID, "weigh").click()

    text_is(driver, "grams", "250 g")
