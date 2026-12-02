#!/usr/bin/env python3
"""Research: current RSI strategy plus recovered old Hilega entry inside EMA zones.
Only fetches market data and writes a new data/research report. No live mutations.
"""
import argparse, ast, base64, copy, csv, hashlib, html, importlib, json, os, sys, types, zlib
from datetime import datetime, timedelta
from pathlib import Path

OLD_SOURCE = 'eJzVPWtTIzmS3/kVNVxs2KYLD/Rj9tZQRNBguh0LmDVmeicIoqKwC+Nov9ZVwHAT898vH3pLZUxvz+wdH7pdVVIqlUrlSylpc3Pz8j5b5sPo49Xpaefyc/rp8OJtegIP6Zezw7fRYj4ZD56b0cly/j/5LLpbzqdReZ9Hj9lkPMxKqLjMizxbDu6jETzuRbN5dLucf82XUTYY5EXR3DjNR9ngOVrOH8rxbBQV5RIKjp6jznE0LqB6mY1n+XBPNBWNh/msHJfPUTYbRo/5shjPZxGgGOW/LqDAuGxubG5ubhAmg/kCKkwX82UZDfN8gc/8BXDLBpOsKPJCFljmi0k2yNX3vBxPc1VbPMf4zzCflBn92hCfp1l5zxWb9+MJdCh9fJsCCUazKWCbEujn9HFXgvsyzT5li08ANI6G42U+KKEXcdQ+7/d+Sfu/XLQv4eGfnb78PXzIJmn+67gUjQDa1G8BDmiWz0blfTrKFmn+iCQaAORxkd7OH2bDbPm8sXHRPe0c/ZJ2jpPN8Fhubvzc7l12uufJ5u3DZDIu7rcB3NvtO3jYfppmb7ffNXea8O90m6Dmw+2nbDl9WGxu9K5O25fJcDwo68N8MEbU0vGszJfABul0PHso8yJ5F9t4wvt0QSOQvIVP3KM0nw3TzmU/2dz90Hq3sxlHE2KPdPf9hw/p4KGc391Bmex2kg+Tk2xSQDcFEyQC/ZgZJR0PE9XnuMjLh0WyeTSfLiY5sOU7YI5sNp+NB9kkmi+BcfPiPlIjtgfc9Ry9jeZ3LeC7YlyOH3M9UFAFOhBHQDXVpYNkp/nXDzF+QE7MZogSMO1yPMij9tnh7k5UTOaL/McCRmfPggVYv9/58acd4mjAajjJgXMn84flZjyYz+7GS2CvCpIusO9FieMNXPavBwAr6fI0ng3nT6rs+XyWx2Jg0wL6CXDEMAD95Qcc7BQGW7zOp9nujqJ3f/kAYOGjwj6dzAdfRXt388lk/oRUPjY6xx35EfoYHZ4fR3VuORpM5kUedXvRdDxczKFj+JsHQVL0R8CusRnfZTChhqmG3iOJAIM2Ho0R1DK/y5dIgGg+mzzDP4Lc5fxhcL8X5YCbhExtb8Y4kWAWcJdb0e28vMdB+BsNAFR+F93m0BiO79vdZvQR5JcumN3OgRfoE/WIfh2834mpBwDzORKDBsJPkDUCllo+Ay7QcASfihKF5AxQR97NYZiZsU3GL7JpnjI30MxPqR6NQWNjY2OY30Uw9OlgOS+KOjJVvABw4/lDAdCWQJCy0dqI4G98F+FnkLxlBHSr18T0r8W1j+3DHv5qtJbZGMj0czZ5yNvL5XxZr3XOfz487Rynx51e+6gP86rWIHB3MFsesRwBq2hTtAuSYFaUGYxNnarEt/P5pBFpCEWEbIkvEDuUos1xcTeejcu8fjeZZyXXazRkkZ39xHy/n+zu7Ogm8Q8UxsNyFpEwUgQiQSP4VL0ErirvkTHmk2GRXN/QFyk90+wRGA/5nqtx593uCmTk60bMz5IYVMds45HJR6R7/yH+8KGBZFL195PHfVFXDluSqPFiVhbf9x/3E9XszcYLPUe61zUijSoi6J9VxDD5725JPHqfD74yB/KbOMrKOFo+QOkaaZcjmCen7dofw48ADpvS4MwmYwk8PTrtXuIz/Z9+7PY/qwcomsL0T4963ctL9RbfXJ52L9rpUfe0e9WzPhx1z/ud86tDxKOy1Pud9Kcd++uqjoHgSdkAQHWqe0c0lVOlZQ4yaU8p7pd5VsxnwGO1o+7ZxWm73z5O352lJ73Ds3Z61rm87Jx/qt0wVD2c0q5pol0xLubAnjAL69TmdU2VS7NS1gWM1OuDrAx06OSqf9VrU3+odd2VrNzWdRNlStWVPgvR57J/eOpDuxvnyLD1GujUGVD9fjy6h/9AbMO/pF3gf1Jf8L+cKCm/0ILsK7IMg9JS5DHh7n+9qZJlhhxbS4ax/JIP+4krslbyBPW6VXvzldGex/fxJB7EIO8TAV+i23D7pAh/vz/Nfq3PsSKhMjkAksPzYBVDdj+fHglagUYD4/yBzRCa2TTnaL59h1lBbaCuTCegESfxLWhc/pnUQbP+tNOQ0xzE4SpILCKFaGXMSQgq08hFe825z7BQJCpINmAkqkckqkRWX8pmUJBq31/IcMdxDqRoEnmt/sekH1Kp7mo1NLrE0NrCmvvxBOooT6nS5CCvVIv3+7nRbSoyWFF8IIvPl2irigqqLtbTBOQqGhG7Jo5vkh8sKtvK9xdCPwsJfSOnJQoMEwPLeNLtt0TNZrYAYTes23RKz7v99PBj92cSkiDeKhGR+tWo97F92v0i6jVU61jaaxR0E6heoVlf0ahfz28UjSAihqY5sIo5dRrEJxbB8KuPJUKlVqCnqPJWIKaKnhzCByhriIzEMa5JxjZHeVnX2gSK/K3WMD/xGykzEW+2vwYH8xWsOFd2kdFho78KTjUjaOJ+6rXb5+vwgK7Sax+H5Ly2mSV+RI/rWtg0rN1o9gW3d75E+iSmhnIod9PYE8asX1IUUAB9xOpG3QPVHvvQxhetVRqVNDFB7VeC2tdaSVuehkawJq/NE6llSDXQZsCRJbsBW9Gdtkve/JAELbGA0ka5jNbCx+7V+fEhGJFg8p0d9o8+G9NaSpwXRtFlMm1PKj2Rtn/uHLfPj7RlaQoP5BRXFxrs7Iyk1x62oiewkDK1N0W5rK8zmqq+mNVC3AgAegwdjD3cbKw1zbRbFaDVeTe1yXV1ISj2/kPa7aUfPqyYml7l4+6Xc1H9A1V//0GaIoYbwE6XcAYQWYGUcgnkM0dzhMLaXsSWEUqEgO4vVdSBppnWejFLJ5ZnpgyOKciVcpxMTk9TrQUammYpxUS0MSnAK/tqtTqIBY5COKpaK8oItNTvmKFTPIcdA7QYxFsKAMm3+4EeaE6osAjZxbYYShV02cwvK5B13oTREME8DKDn4BCd9Noo3smcc4S2ybqC50xbrkaTKjwJPFwUz56DW721RaBVYEAE66zYAKNpxwiYIjqeKHxZ0Zj0bf+YwIFvjmXlDwljeV0bPoAoJHvVEAxg5yMtzHLoxNZu3oR8WTZ37ar1rNx36lIp8Iztt41mOS9hVIscAAyLeuMvu/+980Oy02gEZE4/7ZydtY87h31Q6O1/9tHxl4rA9L6bIALvEH699pfPrb+c1RoHSY3ijTUP6mX7EqPp6dFVv3ty8s3hCPH/m+vaSfcU5DDIQyckEQv+pYmnaMMu/H86XiEr/pBgTYdCTodwGI6uej2wd00XTGpw0aE9Gbd2e7onI+Hqg3xR0ww6e65/1ziEEY4kNGKJXSwbb6yaUooCpsPGApQEmIiG4ovGAT/IBqr1t1lp36lEDUjUKttQuL+mDVXJdM7qujNIOatlfyLa5DBcpMvOp/PDU/Ea1PhZ5/ii2wE+qbYFArDYjqmExYhrUfrb78pKdcWsEevCUQUZqO3Vr0YUSUXXbMM9Fn7OjQlmPEyyyaT+6Bm3JK59psVPVUyquJLRazjt0L9sOOu1gOJ656ZxwItoiIheKeBVAhfo9W7L9C9MR2SV7Z6AJGhqwWN6KBTh0bjVA5ypMX0Na+paujnETI+1btXoiImFAPH2xsFk90VMdM19t6bvWRANVswL9jk5HAT2eedUeZ4GFKtr1cDIQJY63QemicNGsjJJDGuQlkVEfEGtX6ZW+0ZB671RXpdVFh6vkrCV8Q2GuqURlUgWb5WekD98q3BrSycVeB8FGNSijiVi8rVBDlrIIbOChc7Pl9VCqLI5FqSD+XSBi6nKwlXi1e2dV9SSvX4z1kI5m8I1inPqUBpJcRI7Jighb80euXW4hCW0QyDIFJYmMPtatAYtxj0zFmQtI4rzD5TMseXND468kRaXjsu8JMJ5SUSsj4gFECsC+d3EtiGRURK7UtxHHVCLETH0TJNptmBYsSn1RR0ouZ9Aqf0Eywsazx6mObieYi24ZZZX68sr+2SsSVf2i9efRYsghCbPmDZRV1k2PLhg9Y+nD1OBRG7qEMD6HcoU9q545IlhEK29J7MoZtnsVpYl0NC20Gt5Y5t/PFFhSYxcRErFI3y0AQjxg3kqLnng3UEiesL9EJ1sPizQ8K776SMIpyqrREAKfaYZzZhY9ha/0uaJROC6xl9qN+xe7OkPQmaC9HKDomJKfzq8EKbTWeechZUMWZmDOs1GMOwPw1wP7VM2xpQ0HuICJrAzzNwhHsCCRlDUUE7cHgU5zBJZaWcSCBHsRJYdRhBJM/ZAyhQEaiLIP/TFqcUWlADoMgBXcN+aGLrGkNNhU1JpiOGqATsK02ekQS9SKLadDAvsl7Z2JJfrz+ZbCSM8A7AxPxILL9ebA9Ck5Gggu8rFUNzO4S38JNCIdW6VZDXCIbZyruSkUS//lKkikwDTs8NP553+1XF79ZThzmFGZ/0i487xHPGzPnRemB3bSQXriNcP8HaSzhcURcxVEKHIMXtSJHjxaiZ/Is1KMMQLR/js2GTdEVOWcj6j9jRrYw8E8kbSEnYuTVEBpGm9yCd38Va2HBXx1tbXJ/zRsFfui4dFvqw3mqqKU9oqLAbuPiuyslwy9JpIVswfAY+i1mjh26b1UgaoJHqcEasS4hiOFFUUcENJhbFPysB1MFaOrTMMaIRomlKcQIEwDRX10oi22PP+By0UKOvSWVtwTAADL+o6JhTycvpL4apqQLofLc9OFGE+haKK8yFVPKNNyWyy3irbVAsINhezQ4YjwhLQSn+lKKxaCkKHoRr+f0XVSY/YhsyJjqMZZhTiV0p41CMICHLczGZfYjaQBEgKTRLpO9RubhIFwq+oPAShB8nHkYwIdAUJH46LhvL1kAAWm+doeaGA4VkYnn9ZmfB7jJYh/GAodrfhUPMsKwf3lKe+IAFQK6InepX/uhiDBrzNgZnzqJhli+J+XmKH9hRpiwda2YjAiJzkXC9AVaCboIsRp5bKX/5xO8lvtPbPMVQ23TmfE21nc4iawFPTot743QJCGCREpib9Fqs1+tltluRKCvgvy2SSz+q+zGmsGG2RkAukVxpVo8IiHbjdEHEOn9RirOeJRimHDI3sz15BiIQJZ5tcBts2QtNe1DWFmWT9bxFlLKIObEHiY6zoZ9FXKmAac3qV+FGSz+2jv9dom4FjK8U6thHqfezguqITcTBmf23hctQ+PW0fSyugfexG7BV0Ecj24hSqgA5oN/wREqMEbOUKZ15yafJs/su7xE2fW4dVs7K6Cs7jxJpn6/OVgTnLA894xreVDJas0pUWSov5IohSYDKFaSGENDudYp56E9iuItZ18+V0TJsz/PJjvdZHvQ1MYjF87qgG5ja1lj8mzuphsNe2a2Zo6dhfU6RtC3pJ8SXTJyw8BHLaum69QKsw3q4oBiPUpwRa12Mwpqn/4CEKI1NpxLB5eYeGwSQA7hsGlYwhxiJoQv0740woYbw5RKBgaaJDMst/Lev1AenHAapGJg/F6ti+0nBgYmETjfi338Nzw2czUpp/Klvhn9zexvLHNe09q96TUtTLqi5Kl9US8gpjdp4kArFh+7LPudoYtu1s7WFX4WJ4nwn4x6j1jFeNN/VrmYrQTr8cdvqcHpj2u1dHHMN1G3OKX8HDafqPq8PTzkkH1dXFRfey0+dYrmOWh+pz1sRlv9c+/9SnrXHpxSGrO15CYzJx3WuRZMHp+qSoL8UKBOpJVOCdY1yMV+qzSnf8gaaBsALXNgWMLWmp9FQSw3sxv6NbLcvUGlZVDAoateR6FLyGgrQ/Ue6OM4vhBzLaodDWVv5YbSDwugmPRrUdoAr6AQRfrxKlqplXjVNIl35PS4T4rBJhk0mut3dvQvEcEfLstU/aPUrPO+5cHh32joEvL9vtv0sup1I1v7fCF7P1j20goOAmfOZPs3xpfZuis4FmxfUqIQ0GUflQoISu0fThBPCBpQVYet+4Wgl9FYEbmOa7tJEBXsl25TszSYgdhUAKA8z+k07vjHPYMZex3+kHkybxjxWQbOd652ZP7qt1h3Nc6J2Ka1lGISXI3a9QqC5RjBYDloSI/a2r7GS3/iiVJ4wPUi9evNIrTUEMsVD4YhTFCiAodi2XDwPgaZis1zxbiDPFT+CPQHBUyw580SQ3uXgal/fBBA8zC8KlutS/HsbpAOhcruwUFwFpWLVnuqqyLgKVjbVmTQrOC9BDofY/c1qLcgN1DX+5lYbHMSkpUK1+xgzS61iimwqD5djyyvVcA3dOn5YQhWq/6HWO2m5JkVfD2ZGksmu8yOZUFsu4Lloy7G43ja80hNaqWLtiHsKO9t2YyPgZDEbLoT0zZnz7YKf1ilUss6bf3HqqjraIrJA37tbQSiEj83+D/Q6qwyDXyFVwNff8hXCRu6TWY2NzvSzsecAoDp//hLwm808dQpBQ64Esnp1AFs+Bm62zXlrPTiCtZ98FVWXTS14XM53DPvrUC84z5twZ9XalXadKVRt2Vctca1QITEnDHErBc/h0fgaGgGHJ+7sbDIxDk9JehVLT0s8YcKeCXTHYnmVP+HRYEXsMRupf8BRo7oKfIEbVyqyVnseqKH8ssl85V0FhK/N6Ke/D+0pZKvARsPW+YR4LfFJhxXpF5Tfhio0f367m46C3rEOi5CVyFpS5v5oThpyQqNddLyYaGhYzQGpklwGJ61UrKabrFzBZr2vyAA9QqTBTJF6BRaBvc0EdA9TaWGc4x2u5qgFF9AqOvM2gH+ATpurwDbZWPah/hpvrNbq238vj0/BWRwLT/WVnTa3difWS66BXtc6K7irSh5wrFQB5ybMy2xdpIjh2apscLQOZGMqvN97Cn8/U5KImbNDt0ZtsgCf5BEOeK/2oV4bp9OJ7pYUEosEKxEGHZCMr6rhBOpzT3xSmCxtbIqqySmX+Hw3SBQgdNFBVV9e1KxUzybVCmkMVy+LhQfvuYRrVvddGsl4RkwrHnKSOrAoiS3UpIrweBRzB5nViJXVXrnAn9MNXgdoHx7BTYukm5Knaa3FGG54IolfnLSoZi+utgE1GshxKiNxQ/EmxMDAqPnbOgQEYteP2UQe3X9WEsadqgCc8mE9zqoO8XwuzLdcQfRd1kpoxZzn2VqU23YQJmd0WsbBVmREwkaYw8oVMRqTz/Xgh1HTgo4mfJSHU1/WNqbnES5mftbGxwQlb6UdhKH8EfOv69DyRDuLni0RbscA1lrjFOmkmZjc+pgO51Bl51mZD/MMTChclkOT6Zk8EMs1krOo8D245mImiKWvneRD3hZI93IwzaCvZrXTutnet0jrLlCCLJ6sIGjIIdEumSzalg7wtXyg3mfeHirfsnYY1CraUasiyYbAgBOOAMFTNBL/abSr+w9kQLL8KG2Xm2f1UTWwrxljZVTqoxMq70vVeIgZl9dp46G6gmTm4z2ajnKOPFb21ixnRiHCz2QgcB2a87YVl23l7S3/8aceWnCD48sED2UoKGTf+oRGTFliSiOZCvoo9IhgdUvPOmoUc9h7lUZK43JxPYLhhOsLXg2SbY/0mIHtlXR5llkiyB3Iz5NmNzb9+cBKZipRMzWRh2pweBO7egVXIHnt9PiNmBAioHuYNucdakt2icFrZA68EdYU+qf7bJFROSGgDgJy23gcXM9wpIAs7Ut3aVC3//OzO+ioZ2aSkzwYfEVbf/RC/2/F3WwY3KBsNApfsA5PIUJ1Fbw8Ym5ed3mU/BZO0L2NCZ2B79t1osMr2FPzoA+ucH+MBN/+86PQ827QYYMpf8MTWOm6mkGRVgf/YIH4woZggXteCIFce7GEZ0itO9LA6HWqt4jAMC/5J+0u7l/Y/H56n/S9df7i0x/aDcNk8eIdH/c7P7bTfOzxup90v5+2eD6Yi9dDNehFJiEnCJvMqZgx5g4LJl7yahPpbvCPnQp9QsIoCsRNz5kXG34yFwBbhJr1uRA5Mq+mi1gJ5w5YjaFEyNym114ythIzCoPveWlS6/bEQ7GbL/OblptQxwEbd1VP+RZBK1pmE8HSQtQPF1KVKSb4AnVYJWmEbAz59E0w0dSpgSivom+CStVIBWFkyr4Fs7B4GIijzB55i9Y074xqL+rtAyrOyXugLRs5aSvhZAbUWvdGhMnze1rrqLlpbl73Q/crYX0sJY41wdWFPK4dbw0pKS7MMbalnaMg42pk/Gm+YHPJoavG9ak/fTrh9FZREd0OAUPZBXLNWYMVh0qIQ670wVGII67QYMWgVTsbKWVFhhb/aHXh5uPWy1XCcjWbzohwPQGTZSONE2HZ7IA8dWNuJOthZ5UdViG60Xiw72VohB+qa5k0YhjJRW5a96klMy+J9CS/O5mnJXB4rd0KuqHOcRUVUpF6Pt7bImPjdV4NK59OTHw1nBrTtXGYG11ynALL1VjgpIUtKIOZr/KxMVigvv7gIHMheiKsF6lpvx1pv4zoamSecPBFz/oP8wk/m93BkD8YBT62i/SQ13MmHFsdh7wzsz5g/ZndlvqSllje1lE2pWjzEyN2kALMDpREJW45i19Tx+HLbhml1iGq/B5aGjcg7HXVvxt1/422iLehXjTqDshL++30PSBoIs+45IT/OXrfjfoHMBNvbaIVhqzrsUidrRQW+T1DACsYAUYTtIoyrWMsxqURj0/dv8f961oigmWQ6GU+TsTM+jf8E6F+3wmiVsbMtYQ7LQ85jHTcTHLo6arbeXBFTzrijom7ssbu+id1ImyIYLUsyxFUBh1iSMdH4azIS3/Cxwq8cvZey8y3M1EHxHi0Th6pJiLbWU2Nteuiuy2aNjv/xjG7HOI000NZALbJzzHwGWsu8pUPc/ZK6V3q8dA2G9V12Pr3NwFxKjPMr+5977bZ06lfdncFLz0rVshDO0JeU68poPOmxrF30wH/uXl2mVY2pJQ2S7ClvNLRvMmm4M9pZ2uWt1/96AFPlbgzKTC6VpSwLA7ux9SkwMpeTdpTrvR/UFXl+IG3dXuuU59BmbSEBNjc3u3heYxYNxF0r0Sx/kicYTLPnaA6Du+T81kit9hHBxWZKvL6HBDOJr3/I/n7Bj/8vd2zLISsYAnn1WelvzPZDIBQo9LZFy51w/8YuaWKQ0LkUBjreITWc7BhK7FOZfAYvNfxcBR+Pr/kzHuK/KjXPPr7/nfvOyOHzIoCz57p1Ko7RFyNzTx6fr0/TqzpATx20b+QVYg9WbA1fxqB1Yjwk9WnFcf0EZO91azt6eSXffmrsmY60XHbJtxdPr48+SigxQ3lCILG/KihPEuBSy+1cOkLkcrJLVBkrXEUxvSEclx6PxH0o4vovmIu4xohXLynpFuHsaFpTzliWWz3nbFEWzPxAbBxDlKJ75BXRBiw1TY2ZLhq0l2SEBpFCyMQyVB55mKu0QtvkV+HnLnXY33/QOwxewhupaVKSRFysQobe8iQwrhoYTh7z+hQ4JUES1bTTRZ+t2krnfFOHXUSqh10Gu0PE0V0PIEhEWCujzk+DSb9ghlTaBaun1zluy6w52d6LIVIvYy5c1cm705KUDhJwsyzsz+hxWf6XGz2wPhomYfDQBzkPBH+5rGXx4Py2AKsvxwW0wuDEopIV/ckdGC4HEasRD74tYTCz05oSwo130AAJpi6aG6C+mUw4J+IJbwqM7uApmj4UJa8oLcExA9tJbTekEW06AA/Jm96WB25TFkMhuJ7vBeT7xOhaxIcZ2/3D5jrT0LBA3FksRZDncDs0ZMI4NDGzO2yLTpi10+xrziYsGyWCilQkWW3zagd3bbvXOjLIMXwDF5e4Bq9WhmyjfsoWbJ3Sv45xuq71R/JG0NCXx6tPziEJp8yFSmWhtmeY5zWTD6DXbRt7q1PWMbHwbXA2V+zowjydxDgwShLLPjJqJfnVljrCNTAY4ZOi6ItxUJTp7eirD+0rDy1O/UTZU5LlcBMYMKO4AY1H/gK5+4Q6osMpljsiHATaTWHEr3gH2A4/MCXkib2kcfN8yPxymy0NXrETegjonploD6V5AnqBFtue5TJ0oBP+wiupqo955g1LeD62ec4z/hld4xsdzbUmaW2TEpBv39Tf/ri729hiDFT03wFJ1HmTaINXDIiVwURSWDiZilYq9KEjLZXkIyIjffdAqyHlyiKYZm+SMtN5fzxqAbodX12cdo5o/7eKBoggh3nAuOotA7rOyhuemHjosjGe+Gjtl8CX+Gjuk8B38GRvu9DcwNv7Da6JTacKvuibDfnSBNB4+UQQxbIezNVjN6MfCQpCGmqJHY56MPGKg78lcnB4SdFac02McJJYZ9XhJr0KIV1ADUqtQCpPUH/Ti4+eD2m0Z67Bhtr0fc2kImQWqu2eIe0QzYv6OCwhrvok+SYM4/pIpz7iz2aqDh3EeOEUrI1yvtSRcSoj0woHkzwDFbNHL4Onw9hfqs8LscvZx0IxEDdyb7yUkXv71uQp/6fjgOrG5Evxqo12BdMkzYaPaFBhsi3G6Yb1QTwiGaBDq1Br8DVfxtNshlco3+r7agX9Vs/8PRFWzcpAiFkEs/U5WiPnEK09st5Qqe4xfemnihHt0WiJm7Ityg7zQTJozmc4k1hAqTByUwy1Cv+CrgGhkcGAs1TkyI7od1PJRySLF4PmDoxssxcab8q1hFTawPpY/JGTpKNFGQ6z+PqKUIZLhBdvkXZvihaxLtetIZliZTDgNE+8vAWav35QnKat9jarl4H1uu7+DjZRVWnFgjBUVBd88x5p9cj2nzzItFFFNRlWB5hgP+nbcATtxe0otApA99283/F7jHcYz1AomYg47eAZBOZ3cTpXXRqgoiGyKwLwcW85hvZxo5zKN3di316LmTwVARiud3Z4muLF6LTS7BV10Ve33Hzunh7T+aan7fc74bpex4ya5930+Eq2bFoDa2DQcixwnMWWMKMssauj/lVPtGBcs8WHsNIV0yvuinDryyveNBy+hoLhoFNGiqkmF4FrHTqolZBmR4D32iOAv6Hd984IURAMZ68hmhjDZOS6fq4R4m/9oootO0bCL8WBwOZmi4Bgsu5c4z0PYmH9eUHxJN5N0f/lon3JsUmxNC3j6/jOdXRl+t5IBaLsuKsTriilnLeCPKs3PLpNxsX8YYnrSD/v4gbL7jmYj6fyIkG+apm2WFM7dcOglZsIqi9EcsJzr4kwU04M3lclQrDG/RLGouAfkyLj5XWGgqXisg/CsnJ4zeNg1JDKQwU50XjfzDP2ImvBOcuMdXHY/7yb9rpXMDMOxVyDSfNhx5px1TOXoaj5SnA+pno+y60kMFdP++3e+SElwKqd6mrq1kSmh07nyCagOGcZBopqLXRZAwehfQ9O5p1YgnvDSAaSRF616WRvMRKFfZO9cutGwBL347RslL22t2j/u4ZF0K4IWBVGWmPirrcki1FMFmZC+Y0jcqZHFfmL37ynJUCYhjLuTDO55fgcXIi27NnSiN/bWRGjfz8fwndhrdQIOlZCGNrWwehmH1T2v0CvUkjItPGRkTOuPBqVLJ6V68iN0Rq76XmDZ7t/dZEensCk0Vdp4eETV712cMu8uXvMGoI9SX7wIYE2fzL193jQ3yTUuhyL3D0/cuT6oDoFSxmDxso56X46oyl0EKUKZfKxkI/6bBU2MfOh645diz2ZfIWAu/+y4nwDHO7HwOmShgJvmIVE5FOdSOWfQKn66iYH5lp6b23lMsVO5RuMh7WWzpSpuakytZbMlanpaLmxc6CmdnWLM6OMTw1M9p3e4oKDOCqiNczzxWC+eFYh4IaZ6ydGJFF9kWOuZoa7dScgSeyUCdVg1agpe3A5f8Jhtkq14KWTWjQerpFY5N/RJD1PQGjgTRfZbznbaOElET6ykHz8Xyxcf/4vlu6/+D92nV7nObZpYz3FRupGLEgqQtM5yt0SF1Lkc13dXMM7koOBovpAhkmEELNCMo9vjdxo4lUrLMPO+CVmmMYfc7yw6d58R/BkQEqN8aBhvlchDeHZJyaAunT36RyLQdN8dKBw6wpKAJv1gQFBhnlqHiDBPIuy0WBWSTcVD0v0OhaXFZE8ESriK1C1JZtQREy8pt/6m46xibKTbHo7zCJnlbRVsXiK09F1MzwD1I7lGXiJtoSh3QoddVSVvCBmk6Akq5OCOifv2xFhO5X3+Q1hu83Nzcv7bAlm/wQs3B+ZL6NFVt7H6hxKTBJ5v8Mu8cUp5ebRmY94uXIbBcDhqco1E5nTI+NYyzXWBEQfU7wUYGKkIkuGN6yK4Mwzj8Kvsl4EZkZwhTaeMgCtE6eDeFrG01EivhhR5btkujJsGNGJiIL0GqDdNz/Yii2qcYPG5ehXFF9vkMWqqrIH6jYaiCooVKG8WQrXaBlL3+JbfwUZbQUm/6TRyG1eq4Zuqq2/hhWJwGCwAi2PJdWTUX3C49fMdVt7VbVyPU7zsby/R/KzfZmiNnRlp78hGPVyMMnzq16OLuEFQb8Y/VDhJUmK7xpg0rcVeySVhOO+hre+KjZAba9PcTHjVB7Bndi4prY59m4rvo0k/yRgxSp7I7mnwvRaK2z3iu5IrsajUYUJSoStcgCMnSheC25fRJSX+2x6PtVjrpnY56jVXrmOezGOOs1BW7HoHAuTOpA89Xqb0aWmnRV8o417kxLuoIb9RIm0U7eaKQ3LsaaO6AlE2in/IRM0I4bHQ0iZ7O7Uw2CALXqDF7OkcRpSOiphQ2rA6ejFe2Bkj1S+hbXB7cY9tNA4bUXgqXM+LEpJG1ll4IOD9bX1WLntmbNyY/IlpyPv7h0buL4lVXnSCNzNirPOCZV3mIt76R7NBtU9tVLThZsVvoZiFXuormv8HY9LtEkRdrnc2g4vN2LNQuLGXKnaGp654M94d3qnZ93zTh+Pya8+GtDCOjTmlRi9xA3rU+7bZMIL8sAik671kiiwqxmRuJcmjTJJneCe2DoQcNbxi17jVYbD6KUkA9p2x1bWOvXW80dNh4K7uvG/xNKznA=='
OLD_SHA = '15d5e9789697c9f1fb9a5e871084565ec13c54340f2354526c817edce9e7747b'
DEPENDENCY_PINS = {'backend/market_lab/hilega_three_minute_v1/hilega_v2_alignment_replay_v1.py': 'c2f8ca3d2369799fca0433efd193119cdfad557952e7ca878058fd69837f9138', 'backend/market_lab/hilega_three_minute_v1/hilega_directional_coordinator_v1.py': '00671bba1b12a817a5a6bffe0e251413a36cd44e38afd0793a6ff2c22327e543', 'backend/market_lab/hilega_three_minute_v1/hilega_milega_strategy_v1.py': '5f7f9ba25dffeeeb860754bb39cba6212bc18479c8c2fc9ae0fadb060d81fa40', 'backend/market_lab/hilega_three_minute_v1/hilega_milega_bearish_strategy_v1.py': 'bdd3b8b5cb998013a7fef9820414cf6d6a899354e5338b1fed313b115d1a12fd', 'backend/market_lab/hilega_three_minute_v1/hilega_opening_reference_v1.py': '9536ea6a7552388092190fbe7b2cce9806142784e7ae1748726de2f9fde14b0c', 'backend/market_lab/hilega_three_minute_v1/session.py': '209a801ff29057a04ecb4bc2b933cf58f11e13bd047e9cc983a0e7e6c06c1fc1'}
EXPECTED_CURRENT = 'rsi-two-route-1.1.0-3m-rsi-exit-ema-zones-moderate'
ROUTE = 'Old Hilega in-zone'

def sha(raw): return hashlib.sha256(raw).hexdigest()

def inside(frame):
    c=frame['close']
    return [name for name,a,b in (
        ('EMA10_HIGH_EMA30_LOW',frame['ema10_high'],frame['ema30_low']),
        ('EMA10_LOW_EMA30_HIGH',frame['ema10_low'],frame['ema30_high'])) if min(a,b)<=c<=max(a,b)]

def select_entry(original, frame, side, offers):
    ev=copy.deepcopy(original(frame,side));zones=inside(frame)
    if not zones:return ev
    offer=offers.get(side)
    ev['old_hilega_in_zone']=dict(zones=zones,confirmed=bool(offer),evidence=offer)
    if not offer:
        ev['blockers'].append('OLD_HILEGA_IN_ZONE_NOT_CONFIRMED')
        return ev
    # Explicitly replace current RSI/body/EMA30 entry gates in-zone; current exits stay intact.
    ev['selected_route']=ROUTE
    ev['route_checks']={ROUTE:dict(old_setup_confirmed=True,entry_inside_zone=True)}
    ev['eligible_routes']={ROUTE:True};ev['route_blockers']={ROUTE:[]};ev['blockers']=[]
    return ev

def selftest():
    def base(f,s):return dict(selected_route=None,blockers=['NO_NEW_ENTRY_ZONE'],route_checks={},eligible_routes={},route_blockers={})
    f=dict(close=102,ema10_high=105,ema30_low=100,ema10_low=101,ema30_high=104)
    offer=dict(signal_midpoint=102)
    for side in ('CE','PE'):
        assert select_entry(base,f,side,{side:offer})['selected_route']==ROUTE
        assert select_entry(base,f,side,{})['selected_route'] is None
    outside=dict(f,close=110)
    assert select_entry(base,outside,'CE',{'CE':offer})==base(outside,'CE')
    assert inside(dict(f,close=100)) and inside(dict(f,close=105))
    assert inside(dict(f,ema10_high=100,ema30_low=105))==inside(f)
    raw=base(f,'CE');saved=copy.deepcopy(raw)
    select_entry(lambda f,s:raw,f,'CE',{'CE':offer});assert raw==saved
    source=zlib.decompress(base64.b64decode(OLD_SOURCE))
    assert sha(source)==OLD_SHA
    tree=ast.parse(source)
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='frame_check')
    assert '3.0.2-3m-bounded-warmup' in source.decode()
    print('PASS: CE/PE zone routing, no-confirmation blocking, outside-zone parity, inclusive/reversed zones, input immutability and frozen old-source integrity.')

def old_module():
    name='market_lab.hilega_three_minute_v1._zone_research_old_302'
    module=types.ModuleType(name);module.__package__='market_lab.hilega_three_minute_v1'
    sys.modules[name]=module
    source=zlib.decompress(base64.b64decode(OLD_SOURCE))
    if sha(source)!=OLD_SHA:raise ValueError('FROZEN_OLD_SOURCE_CHANGED')
    exec(compile(source,'<frozen-old-hilega-3.0.2>','exec'),module.__dict__)
    return module

def hybrid_module(original):
    name='market_lab.hilega_rsi_two_route_v1._zone_research_hybrid'
    module=types.ModuleType(name);module.__package__=original.__package__
    exec(compile(Path(original.__file__).read_text(),'<isolated-current-engine>','exec'),module.__dict__)
    evaluate=module.evaluate_entry
    module.offers={}
    module.evaluate_entry=lambda frame,side:select_entry(evaluate,frame,side,module.offers)
    return module

def summary(result):
    out=dict(result['summary'])
    out['gross_profit']=sum(max(0,t['points']) for t in result['trades'])
    out['gross_loss']=sum(max(0,-t['points']) for t in result['trades'])
    return out

def trade_print(name,result):
    print('\n'+name)
    print('Side | Route | Setup candle start-end | Entry | Exit | Entry NIFTY | Exit NIFTY | Net | Peak + | Giveback | Reason')
    for t in result['trades']:
        print(' | '.join([t['side'],t['route_name'],t['entry_candle_start'][11:16]+'-'+(datetime.fromisoformat(t['entry_candle_start'])+timedelta(minutes=3)).strftime('%H:%M'),t['entry_time'][11:16],t['exit_time'][11:16],f"{t['entry_price']:.2f}",f"{t['exit_price']:.2f}",f"{t['points']:+.2f}",f"{t['peak_positive_points']:.2f}",f"{t['giveback_points']:.2f}",'; '.join(t['exit_reasons'])]))
    print('CLOSED SUMMARY:',json.dumps(summary(result)))
    t=result['active_trade'];print('OPEN:',json.dumps({k:t.get(k) for k in ('side','route_name','entry_time','entry_price')} if t else None))
    print('OPEN METRICS:',json.dumps(result['open_metrics']))

def report(out,payload):
    out.mkdir(parents=True,exist_ok=False)
    (out/'comparison.json').write_text(json.dumps(payload,indent=2,default=str,allow_nan=False))
    records=[]
    for name,r in payload['results'].items():
        for t in r['trades']:
            records.append(dict(configuration=name,side=t['side'],route=t['route_name'],setup=t['entry_candle_start'],setup_end=(datetime.fromisoformat(t['entry_candle_start'])+timedelta(minutes=3)).isoformat(),exit_policy_owner=t.get('exit_policy_owner','CURRENT_RSI_1_1'),entry=t['entry_time'],exit=t['exit_time'],entry_nifty=t['entry_price'],exit_nifty=t['exit_price'],net=t['points'],result='WIN' if t['points']>0 else 'LOSS' if t['points']<0 else 'FLAT',peak=t['peak_positive_points'],giveback=t['giveback_points'],reason='; '.join(t['exit_reasons'])))
    fields=['configuration','side','route','setup','setup_end','exit_policy_owner','entry','exit','entry_nifty','exit_nifty','net','result','peak','giveback','reason']
    with (out/'trades.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(records)
    esc=lambda v:html.escape(str(v))
    def table(headers,rows):return '<div class="scroll"><table><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr>'+''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</table></div>'
    body='<h1>Combined strategy: route-owned entry and exit audit</h1><p>'+esc(payload['as_of'])+' · NIFTY 50 spot · Research points, costs excluded. Open trades stay open. Previous and hybrid reference use current exits; combined uses the entry route’s own exits.</p><p>Old policy: '+esc(payload['old_version'])+'. This is a hybrid entry experiment, not a restoration of the entire old strategy. Old entry and follow-up must both close inside a current EMA zone. Outside-zone entry rules are unchanged. Combined old-route positions use only their original exits and do not switch exit policy when crossing an EMA zone.</p>'
    body+='<h2>Comparison</h2>'+table(['Configuration','Closed trades','Wins','Losses','Gross profit','Gross loss','Net','Peak sum','Giveback'],[[name]+[round(summary(r).get(k,0),2) for k in ('trades','winners','losers','gross_profit','gross_loss','net_points','peak_positive_points','giveback_points')] for name,r in payload['results'].items()])
    body+='<h2>Entry / exit / points</h2><select id="config"><option value="">Both configurations</option>'+''.join('<option>'+esc(k)+'</option>' for k in payload['results'])+'</select><select id="side"><option value="">Both directions</option><option>CE</option><option>PE</option></select><div id="trades">'
    for r in records:
        colour='win' if r['net']>0 else 'loss'
        body+='<section data-config="'+esc(r['configuration'])+'" data-side="'+r['side']+'"><details><summary class="'+colour+'">'+esc(f"{r['configuration']} · {r['side']} · {r['route']} · {r['entry'][11:16]} → {r['exit'][11:16]} · {r['net']:+.2f} points · {r['result']}")+'</summary>'+table(fields,[[r[k] for k in fields]])+'</details></section>'
    body+='</div><h2>Every signal: passed / blocked / ownership</h2><p>Green ENTRY means an actual model entry. WAIT includes failed entry conditions; a confirmed signal can also be suppressed by existing ownership. Expand a row for exact current gates and frozen old setup/follow-up evidence.</p>'
    for name,r in payload['results'].items():
        for a in r['audit']:
            for side,ev in a['entry_evaluation'].items():
                entered=any(e['event']=='ENTRY' and e['side']==side for e in a['events'])
                colour='win' if entered else 'loss'
                body+='<section data-config="'+esc(name)+'" data-side="'+side+'"><details><summary class="'+colour+'">'+esc(name+' · '+a['decision_time'][11:16]+' · '+side+' · '+('ENTRY ACCEPTED' if entered else ev['status'])+' · '+'; '.join(ev['blockers']))+'</summary><pre>'+esc(json.dumps(dict(frame=a['frame'],evaluation=ev,events=a['events'],exits=a['exit_evaluation'],old_stream=payload['old_audit'].get(a['decision_time'])),indent=2,default=str))+'</pre></details></section>'
    css='body{font:15px system-ui;background:#10212b;color:#e1eef4;padding:24px}.win{color:#62dfad}.loss{color:#f18c8c}summary{padding:10px;cursor:pointer;border-bottom:1px solid #385766}pre{white-space:pre-wrap}table{border-collapse:collapse;white-space:nowrap}th,td{padding:10px;border:1px solid #385766}.scroll{overflow:auto}select{padding:10px;margin:8px}'
    js="for(const id of ['config','side'])document.getElementById(id).onchange=()=>{for(const e of document.querySelectorAll('section[data-config]'))e.hidden=(document.getElementById('config').value&&document.getElementById('config').value!==e.dataset.config)||(document.getElementById('side').value&&document.getElementById('side').value!==e.dataset.side)};"
    (out/'index.html').write_text('<!doctype html><html><meta charset="utf-8"><title>Hilega in-zone research</title><style>'+css+'</style><body>'+body+'<script>'+js+'</script></body></html>')

def route_exit_decision(active,frame,old_context,current_checks,midpoint_exit,reversal,closing):
    """Exit owner is fixed by entry route, never by the current EMA zone."""
    if active is None:return dict(exit=False,reasons=[],checks={})
    old_owned=active.get('route_id')=='OLD_HILEGA_IN_ZONE' or active.get('route_name')==ROUTE
    owner='OLD_HILEGA_3_0_2' if old_owned else 'CURRENT_RSI_1_1'
    if not old_owned:
        passed=closing or reversal or midpoint_exit or current_checks['all_three_exit'] or current_checks['momentum_exit']
        reasons=['SESSION_END_1530'] if closing else ['QUALIFIED_OPPOSITE_ENTRY'] if reversal else ['SIGNAL_MIDPOINT_AND_RSI5_RSI9'] if midpoint_exit else ['ALL_THREE_MOMENTUM_WMA_PRICE'] if current_checks['all_three_exit'] else ['RSI5_RSI9_MOMENTUM'] if current_checks['momentum_exit'] else []
        return dict(exit=bool(passed),reasons=reasons,checks=dict(exit_policy_owner=owner))
    old_frame=old_context.get('frame') or {}
    rsi,ema,wma=(old_frame.get(k) for k in ('rsi9','ema3_rsi','wma21_rsi'))
    import math
    ready=all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (rsi,ema,wma))
    bull=active['side']=='CE'
    rsi_opposite=ready and (rsi<wma if bull else rsi>wma)
    ema_opposite=ready and (ema<wma if bull else ema>wma)
    wma40_pass=ready and (bull or wma>40)
    structural=bool(rsi_opposite and ema_opposite and wma40_pass)
    # Preserve the original asymmetry: only old PE has the confirmed bullish exception.
    bullish_exception=not bull and old_context.get('fully_confirmed_old_bullish') is True
    passed=bool(closing or structural or bullish_exception)
    reasons=['SESSION_END_1530'] if closing else ['OLD_HILEGA_BOTH_RSI9_EMA3_OPPOSITE_WMA21'] if structural else ['OLD_HILEGA_FULLY_CONFIRMED_OPPOSITE_BULLISH'] if bullish_exception else []
    checks=dict(exit_policy_owner=owner,old_indicators_ready=ready,old_rsi9=rsi,old_ema3_rsi=ema,old_wma21_rsi=wma,
        old_rsi_opposite_wma=rsi_opposite,old_ema_opposite_wma=ema_opposite,old_wma40_pass=wma40_pass,
        old_structural_exit=structural,old_confirmed_bullish_exit=bullish_exception,
        ignored_current_checks=copy.deepcopy(current_checks),momentum_exit=False,all_three_exit=False,
        signal_midpoint_rsi_confirmed_exit=False,opposite_entry_exit=bullish_exception,
        normal_exit_pass=structural,current_exit_rules_ignored=True)
    return dict(exit=passed,reasons=reasons,checks=checks)

def route_owned_module(original):
    name='market_lab.hilega_rsi_two_route_v1._route_owned_exit_research'
    module=types.ModuleType(name);module.__package__=original.__package__
    source=Path(original.__file__).read_text()
    before="""        if active and (closing or reversal or midpoint_exit or exits['all_three_exit'] or exits['momentum_exit']):
            reasons=['SESSION_END_1530'] if closing else ['QUALIFIED_OPPOSITE_ENTRY'] if reversal else ['SIGNAL_MIDPOINT_AND_RSI5_RSI9'] if midpoint_exit else ['ALL_THREE_MOMENTUM_WMA_PRICE'] if exits['all_three_exit'] else ['RSI5_RSI9_MOMENTUM']"""
    after="""        owned_exit=route_exit_decision(active,frame,old_context,exits,midpoint_exit,reversal,closing)
        if exits is not None:exits.update(owned_exit['checks'])
        if active and owned_exit['checks'].get('current_exit_rules_ignored'):
            midpoint_exit=False
        if active and owned_exit['exit']:
            reasons=owned_exit['reasons']"""
    if source.count(before)!=1:raise ValueError('CURRENT_EXIT_ENGINE_SHAPE_CHANGED')
    module.route_exit_decision=route_exit_decision;module.old_context={}
    exec(compile(source.replace(before,after),'<isolated-route-owned-exits>','exec'),module.__dict__)
    evaluate=module.evaluate_entry;module.offers={}
    module.evaluate_entry=lambda frame,side:select_entry(evaluate,frame,side,module.offers)
    return module

def exit_selftest():
    checks=dict(momentum_exit=True,all_three_exit=False)
    old_ce=dict(side='CE',route_id='OLD_HILEGA_IN_ZONE',route_name=ROUTE)
    old_pe=dict(old_ce,side='PE')
    def context(r=55,e=54,w=50,confirmed=False):
        return dict(frame=dict(rsi9=r,ema3_rsi=e,wma21_rsi=w),fully_confirmed_old_bullish=confirmed)
    decision=lambda active,ctx,midpoint=False,rev=False,close=False:route_exit_decision(active,{},ctx,checks,midpoint,rev,close)
    assert not decision(old_ce,context(),midpoint=True,rev=True)['exit'], 'Old CE must ignore RSI5/midpoint/generic opposite'
    assert not decision(old_ce,context(r=49,e=51))['exit'], 'Both RSI9 and EMA3 must cross WMA'
    assert decision(old_ce,context(r=49,e=48))['exit']
    assert decision(old_pe,context())['exit']
    assert not decision(old_pe,context(r=45,e=44,w=40))['exit'], 'WMA=40 must not pass old PE exit'
    assert not decision(old_pe,context(r=44,e=43,w=39))['exit']
    assert decision(old_pe,context(r=44,e=43,w=39,confirmed=True))['exit'], 'Old bullish exception retained below WMA40'
    assert not decision(old_ce,context(confirmed=True))['exit'], 'No symmetric PE reversal exit added to old CE'
    assert decision(old_ce,context(),close=True)['reasons']==['SESSION_END_1530']
    current=dict(side='CE',route_id='NORMAL_ROUTE',route_name='Normal Route')
    assert decision(current,context())['reasons']==['RSI5_RSI9_MOMENTUM']
    assert decision(current,context(),rev=True)['reasons']==['QUALIFIED_OPPOSITE_ENTRY']
    assert decision(old_pe,{})['exit'] is False
    saved=copy.deepcopy(checks);decision(old_ce,context());assert checks==saved
    print('PASS: old/current exit ownership, old CE dual-WMA exit, old PE strict WMA>40 and bullish exception, current exit parity, no generic opposite exit on old CE, cutoff and missing-data hold.')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--day',default='2026-12-01');parser.add_argument('--self-test',action='store_true');parser.add_argument('--input-report',type=Path,help='Reuse raw_minutes from a full-session comparison.json');args=parser.parse_args()
    selftest();exit_selftest()
    if args.self_test:return
    repo=Path.cwd();sys.path.insert(0,str(repo/'backend'))
    from dotenv import load_dotenv
    load_dotenv(repo/'.env')
    from market_lab.domain import IST
    from market_lab.hilega_rsi_two_route_v1 import engine as current
    from market_lab.hilega_rsi_two_route_v1.data import seed,aggregate,load
    from market_lab.hilega_rsi_two_route_v1.live import normalize_prefix
    from market_lab.upstox_live_shadow_sources_v1 import UpstoxLiveShadowSourcesV1
    from market_lab.hilega_three_minute_v1.hilega_v2_alignment_replay_v1 import ExitFirstCanonical
    from market_lab.hilega_three_minute_v1.hilega_milega_strategy_v1 import FiveMinuteBar,SessionState
    from market_lab.hilega_three_minute_v1.hilega_milega_bearish_strategy_v1 import BearishSessionState
    from market_lab.hilega_three_minute_v1.hilega_opening_reference_v1 import capture_opening_reference,confirmation_reference
    if current.VERSION!=EXPECTED_CURRENT:raise ValueError('CURRENT_STRATEGY_VERSION_CHANGED:'+current.VERSION)
    now=datetime.now(IST);day=datetime.strptime(args.day,'%Y-%m-%d').date()
    if day>now.date():raise ValueError('FUTURE_SESSION_NOT_ALLOWED')
    print('DATE:',day,'| previous RSI / hybrid current exits / combined route-owned exits',flush=True)
    source=None if args.input_report else UpstoxLiveShadowSourcesV1(os.getenv('UPSTOX_ACCESS_TOKEN',''))
    if args.input_report:
        saved=json.loads(args.input_report.read_text())
        if saved.get('session_date')!=str(day):raise ValueError('INPUT_REPORT_SESSION_MISMATCH')
        from market_lab.hilega_rsi_two_route_v1.calendar import validate_rows
        raw=validate_rows(saved['raw_minutes'],day)
        complete,forming=raw,[]
        acquisition='EXISTING_VALIDATED_RESEARCH_INPUT'
        print('Using validated full-session input from:',args.input_report,flush=True)
    elif day==now.date():
        objects=source.nifty_intraday_1m(now=now)
        raw=[dict(timestamp=c.timestamp.astimezone(IST).isoformat(),open=float(c.open),high=float(c.high),low=float(c.low),close=float(c.close),volume=getattr(c,'volume',None)) for c in objects]
        complete,forming=normalize_prefix(raw,day,now)
        acquisition='FRESH_INTRADAY'
    else:
        from market_lab.hilega_rsi_two_route_v1.calendar import fetch_session,session_day
        if not session_day(day):raise ValueError('NON_TRADING_SESSION:'+str(day))
        print('Fetching fresh historical NIFTY 50 candles for',day,flush=True)
        raw=fetch_session(source,day)
        complete,forming=raw,[]
        acquisition='FRESH_HISTORICAL_VALIDATED_FULL_SESSION'
    references=complete+forming
    grid=complete[1:] if str(day)=='2026-11-08' else complete
    ready=aggregate(grid[:len(grid)//3*3]);available={r['timestamp'] for r in references}
    print('Completed minutes:',len(complete),'| full 3m candles:',len(ready),flush=True)
    print('Loading same 20 verified warmup sessions for all three configurations...',flush=True)
    warm,evidence=seed(repo,day)
    for name,expected in DEPENDENCY_PINS.items():
        if sha((repo/name).read_bytes())!=expected:raise ValueError('OLD_SETUP_DEPENDENCY_CHANGED:'+name)
    old=old_module();hybrid=hybrid_module(current);owned=route_owned_module(current)
    baseline=current.Engine(str(day),warm);candidate=hybrid.Engine(str(day),warm);combined=owned.Engine(str(day),warm)
    zone_tracker=current.Indicators()
    for b in warm:zone_tracker.update(b)
    c=ExitFirstCanonical();tracker=old.PriceFrames();g=old.make_gate(tracker.frames)
    convert=lambda b:FiveMinuteBar(datetime.fromisoformat(b['start']),b['open'],b['high'],b['low'],b['close'],None)
    for b in warm:c.on_bar(convert(b));tracker.seed(convert(b))
    opening=capture_opening_reference(c,day)
    c.bullish.session=SessionState(session_date=day);c.bearish.session=BearishSessionState(session_date=day)
    for eng in (c.bullish,c.bearish):eng.previous_indicators=None;eng.previous_bar=None
    c.trade_owner='NONE';c.session_date=day
    zone_frames={};old_audit={};offers_count=0
    for b in ready:
        boundary=datetime.fromisoformat(b['start'])+timedelta(minutes=3);at=boundary.isoformat()
        if boundary.strftime('%H:%M')!='15:30' and at not in available:break
        frame=dict(b,**zone_tracker.update(b));zone_frames[at]=frame
        # Old policy is an entry-candidate generator here. The hybrid owns trades and exits.
        # Reset only its model owner, retaining pending setup/follow-up/watch state.
        g.owner='NONE';g.active=None
        ref=confirmation_reference(c.bullish.previous_indicators,opening,boundary-timedelta(minutes=1))
        result=old._advance_standard(c,g,convert(b),ref,tracker)
        offers={};notes=[]
        for e in result['entries']:
            side='CE' if old.direction(e)=='BULLISH' else 'PE'
            details=copy.deepcopy(e.details.get('combined_entry') or {})
            setup=details.get('signal_time')
            if setup and datetime.fromisoformat(setup)>boundary:raise ValueError('FUTURE_SETUP')
            setup_frame=zone_frames.get(setup)
            valid=bool(inside(frame) and setup_frame and inside(setup_frame))
            note=dict(side=side,confirmed_at=at,setup_time=setup,entry_zones=inside(frame),setup_zones=inside(setup_frame) if setup_frame else [],eligible_in_zone=valid,evidence=details)
            notes.append(note)
            if valid:offers[side]=note
        hybrid.offers=offers;owned.offers=offers;offers_count+=len(offers)
        owned.old_context=dict(frame=copy.deepcopy(result['frame']),fully_confirmed_old_bullish=any(old.direction(e)=='BULLISH' for e in result['entries']))
        old_audit[at]=dict(confirmed_candidates=notes,checks=result['checks'],policy_events=result['policy_events'],old_frame=result['frame'])
        a=baseline.advance(b,references);h=candidate.advance(b,references)
        assert all(a['frame'][k]==h['frame'][k]==frame[k] for k in ('close','rsi9','ema10_high','ema10_low','ema30_high','ema30_low'))
        if candidate.active and any(e['event']=='ENTRY' and e.get('route_name')==ROUTE for e in h['events']):
            t=candidate.active;offer=offers[t['side']];origin=zone_frames[offer['setup_time']]
            # Current midpoint exit uses the ORIGINAL old setup's high/low.
            t['entry_frame']=copy.deepcopy(origin);t['entry_candle_start']=origin['start'];t['route_id']='OLD_HILEGA_IN_ZONE';t['old_hilega_evidence']=offer
        before_owner=combined.active.get('exit_policy_owner') if combined.active else None
        ca=combined.advance(b,references)
        ca['exit_policy_owner_before']=before_owner
        if combined.active:
            t=combined.active
            t['exit_policy_owner']='OLD_HILEGA_3_0_2' if t['route_name']==ROUTE else 'CURRENT_RSI_1_1'
            if any(e['event']=='ENTRY' for e in ca['events']) and t['route_name']==ROUTE:
                offer=offers[t['side']];origin=zone_frames[offer['setup_time']]
                t['entry_frame']=copy.deepcopy(origin);t['entry_candle_start']=origin['start'];t['route_id']='OLD_HILEGA_IN_ZONE';t['old_hilega_evidence']=offer
        ca['exit_policy_owner_after']=combined.active.get('exit_policy_owner') if combined.active else None
        assert all(ca['frame'][k]==a['frame'][k] for k in ('close','rsi9','ema10_high','ema10_low','ema30_high','ema30_low'))
    new_result=combined.result()
    new_result.update(strategy_id='HILEGA_COMBINED_ROUTE_SPECIFIC_EXIT_V1',strategy_version='combined-route-owned-exits-0.1.0-research',research_reference='OLD_3_0_2_ENTRY_EXIT_PLUS_CURRENT_1_1_ENTRY_EXIT')
    results={'PREVIOUS_CURRENT_STRATEGY':baseline.result(),'HYBRID_CURRENT_EXITS_REFERENCE':candidate.result(),'COMBINED_ROUTE_OWNED_EXITS':new_result}
    if not baseline.audits:raise ValueError('NO_COMPLETED_DECISION_WITH_ENTRY_REFERENCE')
    for name,r in results.items():trade_print(name,r)
    print('LAST DECISION:',baseline.audits[-1]['decision_time'],'| qualified old in-zone offers:',offers_count)
    print('NET CHANGE VS PREVIOUS:',round(summary(results['COMBINED_ROUTE_OWNED_EXITS'])['net_points']-summary(results['PREVIOUS_CURRENT_STRATEGY'])['net_points'],2))
    print('NET CHANGE VS HYBRID CURRENT EXITS:',round(summary(results['COMBINED_ROUTE_OWNED_EXITS'])['net_points']-summary(results['HYBRID_CURRENT_EXITS_REFERENCE'])['net_points'],2))
    out=repo/'data/research'/('hilega-combined-route-exits-'+str(day)+'-'+now.strftime('%Y%m%dT%H%M%S%f'))
    payload=dict(as_of=now.isoformat(),session_date=str(day),current_version=current.VERSION,old_version=old.VERSION,old_source_sha256=OLD_SHA,acquisition=acquisition,warmup=evidence,results=results,old_audit=old_audit,raw_minutes=raw,rules=dict(old_setups='ENTRY_ONLY_FLAT_CANDIDATE_STREAM',old_bullish_exit_exception='FULL_OLD_CONFIRMATION_REQUIRED; CLOSE_PE_THEN_ENTER_CE_ONLY_IF_SELECTED_ROUTE_QUALIFIES',setup_and_confirmation_inside_zone=True,exit_policy='ENTRY_ROUTE_OWNED; OLD_HILEGA_3_0_2_OR_CURRENT_RSI_1_1',midpoint='ORIGINAL_OLD_SETUP',outside_zone='CURRENT_UNCHANGED',live_state_changed=False))
    report(out,payload)
    # Read-only source snapshot for preparing the native installer; never include .env or credentials.
    review_names=[
        'backend/market_lab/hilega_rsi_two_route_v1/'+n for n in
        ('__init__.py','engine.py','policy.py','native_replay.py','native_inspection.py','api.py')]
    review_names += ['backend/market_lab/hilega_three_minute_v1/'+n for n in
        ('hilega_combined_policy_v1.py','hilega_alignment_dual_exit_live_v1.py','hilega_combined_replay_v1.py')]
    review_names += ['frontend/src/hilegaHistoricalReplay.tsx','frontend/src/hilegaMilegaShadow.tsx',
        'frontend/src/hilegaDirectionalAuditOverlay.ts','frontend/src/hilegaDecisionTable.tsx',
        'backend/market_lab/hilega_directional_candle_ui_v1.py',
        'hilega_policy_live/native_contract.py','hilega_policy_live/native_routing.py',
        'hilega-operational-lifecycle-tools-6cexrur_/manifest.json',
        'hilega-operational-lifecycle-tools-6cexrur_/cli.py',
        'hilega-reference-service-stage-yup3_wr1/lifecycle_reference_service.py']
    review={}
    for name in review_names:
        source_path=repo/name
        if source_path.is_symlink():raise ValueError('REVIEW_SOURCE_SYMLINK:'+name)
        if source_path.is_file():
            raw_source=source_path.read_bytes();review[name]=sha(raw_source)
            destination=out/'vm-review'/name;destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(raw_source)
    (out/'vm-review'/'source-sha256.json').write_text(json.dumps(review,indent=2))
    import zipfile
    with zipfile.ZipFile(str(out)+'.zip','w',zipfile.ZIP_DEFLATED) as z:
        for p in out.rglob('*'):
            if p.is_file():z.write(p,str(p.relative_to(out)))
    print('HTML:',out/'index.html');print('UPLOAD ZIP:',str(out)+'.zip')
    print('Research only. Validated NIFTY input for requested date; no live files, services, controls, journals or orders changed. Costs excluded.')

if __name__=='__main__':main()

