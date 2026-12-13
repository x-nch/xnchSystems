from textual.app import App, ComposeResult
from textual.widgets import Header, Footer, Static, Button
from textual.containers import Vertical

class XNCHConsole(App):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("XNCH Core Control", id="title"),
            Button("Wake Core", id="wake"),
            Button("SSH Into Core", id="ssh"),
            Button("Show Stats", id="stats"),
        )
        yield Footer()

    def on_button_pressed(self, event):
        if event.button.id == "wake":
            self.run_wake()
        elif event.button.id == "ssh":
            self.run_ssh()
        elif event.button.id == "stats":
            self.run_stats()

    def run_wake(self):
        import os
        os.system("wakeonlan -i 192.168.50.255 d8:43:ae:9e:93:52")

    def run_ssh(self):
        import os
        os.system("ssh x-nch@192.168.50.2")

    def run_stats(self):
        import os
        os.system("ssh x-nch@192.168.50.2 'htop'")

if __name__ == "__main__":
    XNCHConsole().run()
