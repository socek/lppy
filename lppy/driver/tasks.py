from asyncio import sleep
from asyncio import wait_for
from struct import pack
from time import monotonic

from serial.serialutil import SerialException

from lppy.driver.consts import Commands
from lppy.driver.devices import LPDevice


async def repaint_task(device: LPDevice):
    """Paint the screen and the button colors every 0.1 s; dim the device when it is idle."""
    await device.repaint_buffer()
    while device.state:
        await sleep(0.1)
        try:
            await device.repaint_buffer()
            await device.refresh_button_color()
            await device.check_idle()
        except SerialException:
            device.state = False
            break


async def state_task(device: LPDevice):
    """Fetch external state for the resolvers on the current page, separately from painting."""
    while device.state:
        now = monotonic()
        for resolver in device.pages[device.current_page].get_all_resolvers():
            await resolver.refresh_state(now)
        await sleep(0.05)


async def communicate(device: LPDevice):
    assert device.reader
    while device.state:
        try:
            result: bytearray = await wait_for(
                device.reader.readexactly(3), timeout=device.timeout
            )
        except TimeoutError:
            continue
        except SerialException:
            device.state = False
            break
        try:
            assert result[0] == 130
        except AssertionError:
            ic(result[0])
            raise
        payloud_length = result[1] - 1
        payload = await wait_for(
            device.reader.readexactly(payloud_length), timeout=device.timeout
        )
        await device.handle_command(payload)
    try:
        await device.paint_image(device._new_image())
        brightness = pack("B", 0)
        await device.write_command(Commands.SET_BRIGHTNESS, bytearray(brightness))
        await sleep(0.1)
    except SerialException:
        pass
