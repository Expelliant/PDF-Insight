import fitz

doc = fitz.open()
page = doc.new_page()
page.insert_text((50, 50), "This is a test PDF for verification.", fontsize=20)
page.insert_text((50, 100), "It contains some sample text to extract.", fontsize=14)
doc.save("test_document.pdf")
print("Created test_document.pdf")
