import evdev
from evdev import UInput, ecodes as e

class MouseController:
    """Base class for mouse control. Allows swapping out backends later."""
    def move(self, dx, dy):
        pass
        
    def click(self, left=True):
        pass
        
    def __del__(self):
        pass

class EvdevMouseController(MouseController):
    """
    Linux kernel-level mouse controller using uinput.
    Uses RELATIVE coordinates (EV_REL). This completely bypasses Wayland's strict
    Absolute Touchscreen and Tablet security restrictions, guaranteeing cursor movement!
    """
    def __init__(self, screen_w=1920, screen_h=1080):
        self.screen_w = screen_w
        self.screen_h = screen_h
        
        cap = {
            e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
            e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL]
        }
        
        try:
            self.ui = UInput(cap, name='Laser-Eyes-Relative-Mouse')
        except Exception as ex:
            print("ERROR: Could not create uinput device.")
            raise ex
            
        self.accumulated_dx = 0.0
        self.accumulated_dy = 0.0
        self.accumulated_scroll = 0.0

    def scroll(self, dy):
        """Accumulates scroll amount and injects REL_WHEEL"""
        self.accumulated_scroll -= (dy * 0.02) # Scroll up when looking up
        steps = int(self.accumulated_scroll)
        if steps != 0:
            self.ui.write(e.EV_REL, e.REL_WHEEL, steps)
            self.ui.syn()
            self.accumulated_scroll -= steps

    def move(self, dx, dy):
        """Take a floating point relative delta and accumulate it."""
        self.accumulated_dx += dx
        self.accumulated_dy += dy
        
        int_dx = int(self.accumulated_dx)
        int_dy = int(self.accumulated_dy)
        
        if int_dx != 0 or int_dy != 0:
            self.ui.write(e.EV_REL, e.REL_X, int_dx)
            self.ui.write(e.EV_REL, e.REL_Y, int_dy)
            self.ui.syn()
            
            # Keep the floating point remainder
            self.accumulated_dx -= int_dx
            self.accumulated_dy -= int_dy

    def center_cursor(self):
        """Wayland Hack: Force cursor to 0,0 then to center."""
        # Send massive negative to hit 0,0 top left
        self.ui.write(e.EV_REL, e.REL_X, -10000)
        self.ui.write(e.EV_REL, e.REL_Y, -10000)
        self.ui.syn()
        
        # Send exact positive to hit center
        self.ui.write(e.EV_REL, e.REL_X, int(self.screen_w / 2))
        self.ui.write(e.EV_REL, e.REL_Y, int(self.screen_h / 2))
        self.ui.syn()
        
        self.accumulated_dx = 0.0
        self.accumulated_dy = 0.0

    def click(self, left=True):
        btn = e.BTN_LEFT if left else e.BTN_RIGHT
        self.ui.write(e.EV_KEY, btn, 1)
        self.ui.syn()
        self.ui.write(e.EV_KEY, btn, 0)
        self.ui.syn()

    def __del__(self):
        if hasattr(self, 'ui'):
            self.ui.close()
