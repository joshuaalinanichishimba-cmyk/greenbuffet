# Putting the system on phones, tablets and computers

The Green Buffet is an installable web app (a PWA). Installed, it:
- opens from the home screen with its own icon, full screen;
- keeps its screens on the device, so the till can take cash sales when the internet drops;
- updates itself the next time it opens with the connection up.

Nothing comes from an app store, and there is nothing to approve per phone.

## How staff install it

1. Open the system's address on the phone.
2. Tap **Install the app on this phone or computer** under the sign-in form, or go straight to `/install`.
3. The page shows the steps for that device:

| Device | How |
|---|---|
| Android (Chrome, Samsung Internet, Edge) | Tap **Install the app**, then **Install**. If there is no button: the three-dot menu, then **Install app** |
| iPhone and iPad | Must be **Safari**. Tap **Share**, then **Add to Home Screen**, then **Add**. Apple gives websites no install button, so the page shows these steps |
| Windows or Mac (Chrome or Edge) | **Install the app**, or the install icon at the right end of the address bar |

**Opening the page on a phone without typing the address:** on a computer, the install page shows a code to scan. On the server computer itself, the page is open on `localhost`, which a phone cannot reach. So the code points to the computer's address on the restaurant's Wi-Fi instead. The server only tells that address to someone sitting at the server computer.

**Once installed:** the account menu stops offering **Install the app**. The app also has shortcuts: press and hold its icon for Till, Kitchen board, Business analytics and My clocking.

## The one condition: https

Every phone browser refuses to install a site that is not on **https**. The single exception is `localhost`, so the server computer itself can always install.

That gives three situations:

| How the system is reached | Use it in the browser | Install it as an app |
|---|---|---|
| `http://localhost:8000` on the server computer | Yes | Yes |
| `http://192.168.x.x:8000` from a phone on the restaurant Wi-Fi | Yes | **No**. The install page says so plainly instead of showing a button that cannot work |
| `https://app.<your domain>` (the cloud set-up) | Yes | Yes, on every phone, from anywhere |

So "install on any phone" needs an https address. The ways to get one, cheapest first:

1. **The cloud set-up already prepared.** This is the recommended route.
   - Vercel and Render give https automatically on your own domain. See CLOUD-DEPLOYMENT-GUIDE.md.
   - Every phone installs from `https://app.<domain>`, on Wi-Fi or mobile data.
   - It needs the domain, the accounts and the owners' approval to pay.
2. **A Cloudflare Tunnel from the restaurant computer.**
   - Free, with a real certificate on a name like `pos.<domain>`.
   - Nothing is opened on the router.
   - It needs the domain on a free Cloudflare account and a small program running on the server computer.
   - The system becomes reachable from the internet, which is the same as the cloud route, so the same go-live checks apply first.
3. **A home-made certificate on the restaurant network.**
   - It works without internet.
   - Every phone has to be told to trust a certificate by hand. On iPhone that is a profile download plus a switch in Settings.
   - A trusted root certificate on staff phones is itself a risk if it is ever copied.
   - It is not recommended, and it has not been built.

None of these has been set up. Each needs an owner decision, and options 1 and 2 need a domain.

## What was checked

- **Chrome's own install check:** it finds no problem with the manifest, icons or service worker. That includes the icons that suit Android's round and square shapes, and the store-style screenshots Android and Windows show in their install window.
- **Screen fit:** every screen was opened at eleven sizes:
  - phones from 320 to 414 pixels wide;
  - a phone on its side;
  - tablets;
  - laptops;
  - a 1920 pixel monitor.

  No screen scrolls sideways at any of them. On very wide monitors the pages now use the extra width.
