# Community Guides

> [!NOTE]
> This is community-contributed. Due to environment, setup, or networking differences, results may vary. Please open a PR to improve it instead of creating an issue, as the maintainer is not actively maintaining it.


Use the official installation guides at first and use community content as supplementary material. (Ordered by last update time)

- ▶ [Discover & Monitor Your Network with This Self-Hosted Open Source Tool - Lawrence Systems](https://www.youtube.com/watch?v=R3b5cxLZMpo) (June 2025)
- ▶ [Home Lab Network Monitoring - Scotti-BYTE Enterprise Consulting Services](https://www.youtube.com/watch?v=0DryhzrQSJA) (July 2024)
- 📄 [How to Install NetAlertX on Your Synology NAS - Marius hosting](https://mariushosting.com/how-to-install-pi-alert-on-your-synology-nas/) (Updated frequently)
- 📄 [Using the PiAlert Network Security Scanner on a Raspberry Pi - PiMyLifeUp](https://pimylifeup.com/raspberry-pi-pialert/)
- ▶ [How to Setup Pi.Alert on Your Synology NAS - Digital Aloha](https://www.youtube.com/watch?v=M4YhpuRFaUg)
- 📄 [防蹭网神器，网络安全助手 | 极空间部署网络扫描和通知系统『NetAlertX』](https://blog.csdn.net/qq_63499861/article/details/141105273)
- 📄 [시놀/헤놀에서 네트워크 스캐너 Pi.Alert Docker로 설치 및 사용하기](https://blog.dalso.org/article/%EC%8B%9C%EB%86%80-%ED%97%A4%EB%86%80%EC%97%90%EC%84%9C-%EB%84%A4%ED%8A%B8%EC%9B%8C%ED%81%AC-%EC%8A%A4%EC%BA%90%EB%84%88-pi-alert-docker%EB%A1%9C-%EC%84%A4%EC%B9%98-%EB%B0%8F-%EC%82%AC%EC%9A%A9) (July 2023)
- 📄 [网络入侵探测器Pi.Alert (Chinese)](https://codeantenna.com/a/VgUvIAjZ7J) (May 2023)
- ▶ [Pi.Alert auf Synology & Docker by - Jürgen Barth](https://www.youtube.com/watch?v=-ouvA2UNu-A) (March 2023)
- ▶ [Top Docker Container for Home Server Security - VirtualizationHowto](https://www.youtube.com/watch?v=tY-w-enLF6Q) (March 2023)
- ▶ [Pi.Alert or WatchYourLAN can alert you to unknown devices appearing on your WiFi or LAN network - Danie van der Merwe](https://www.youtube.com/watch?v=v6an9QG2xF0) (November 2022)

## Community Projects

Community-built companion hardware/firmware that works with NetAlertX, maintained independently of this repo. Open an issue in the respective project's repo for support, not here.

- 📦 [netalertx_cyd_satellite](https://github.com/mauricio-camayo/netalertx_cyd_satellite) - ESP32 CYD firmware that runs `WIFICANARY` checks and an ARP sweep, pushing both to a hub via the [`SYNC` plugin](https://docs.netalertx.com/plugins/sync). No prebuilt binaries - build it yourself with PlatformIO.
- 📦 [netalertx_rpi0_satellite](https://github.com/mauricio-camayo/netalertx_rpi0_satellite) - Raspberry Pi Zero W build that runs NetAlertX natively (no Docker) with `ARPSCAN` + `WIFICANARY` + `SYNC`, with an optional e-ink display and web page. Requires NetAlertX v26.11.0 or newer on the hub (`WIFICANARY` scan-timeout fix). The "Update NetAlertX" web button hasn't been tested on real hardware yet - see the project's README.

Maintainer and point of contact for both: [mauricio-camayo](https://github.com/mauricio-camayo).


