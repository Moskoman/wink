Drop Inter's TTFs here (from the release zip at rsms.me/inter -- OFL
license, bundling is fine). theme.py registers every .ttf/.otf in this
folder at startup; if none load, the UI falls back to Segoe UI.

Wanted (maps 1:1 onto the brand sheet's weights):

    Inter-Regular.ttf
    Inter-Medium.ttf
    Inter-SemiBold.ttf
    Inter-Bold.ttf

(InterVariable.ttf alone also works.)
